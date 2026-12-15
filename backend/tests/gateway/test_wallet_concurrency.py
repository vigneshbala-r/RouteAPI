
import threading
import uuid
from concurrent.futures import ThreadPoolExecutor
from decimal import Decimal

from sqlalchemy import select

from app.core.database import SessionLocal
from app.models.billing import Wallet, WalletTransaction
from app.models.identity import Tenant
from app.services.billing import reserve_wallet


def test_concurrent_reservations_cannot_overspend():
    tenant_id = uuid.uuid4()
    tenant_slug = f"concurrency-test-{uuid.uuid4().hex}"

    # Create an isolated tenant and wallet.
    with SessionLocal() as db:
        tenant = Tenant(
            name="Concurrency Test",
            slug=tenant_slug,
            is_active=True,
        )
        db.add(tenant)
        db.flush()

        tenant_id = tenant.id

        wallet = Wallet(
            tenant_id=tenant_id,
            currency="INR",
            balance=Decimal("10.00000000"),
            reserved_balance=Decimal("0"),
        )
        db.add(wallet)
        db.commit()

    barrier = threading.Barrier(2)

    def attempt_reservation(reference_id):
        with SessionLocal() as db:
            wallet = db.execute(
                select(Wallet).where(
                    Wallet.tenant_id == tenant_id
                )
            ).scalar_one()

            barrier.wait(timeout=10)

            try:
                reserve_wallet(
                    db,
                    wallet,
                    reference_id,
                    Decimal("7.00000000"),
                )
                db.commit()
                return "success"
            except ValueError:
                db.rollback()
                return "insufficient"

    try:
        with ThreadPoolExecutor(max_workers=2) as executor:
            results = list(
                executor.map(
                    attempt_reservation,
                    [
                        f"concurrency-{uuid.uuid4()}",
                        f"concurrency-{uuid.uuid4()}",
                    ],
                )
            )

        assert results.count("success") == 1
        assert results.count("insufficient") == 1

        with SessionLocal() as db:
            wallet = db.execute(
                select(Wallet).where(
                    Wallet.tenant_id == tenant_id
                )
            ).scalar_one()

            assert wallet.balance == Decimal("10.00000000")
            assert wallet.reserved_balance == Decimal("7.00000000")
            assert wallet.reserved_balance <= wallet.balance

            reservations = (
                db.query(WalletTransaction)
                .filter(
                    WalletTransaction.wallet_id == wallet.id,
                    WalletTransaction.transaction_type == "reservation",
                )
                .all()
            )

            assert len(reservations) == 1
            assert reservations[0].status == "pending"

    finally:
        # Clean up only this test's isolated records.
        with SessionLocal() as db:
            test_wallet = db.execute(
                select(Wallet).where(
                    Wallet.tenant_id == tenant_id
                )
            ).scalar_one_or_none()

            if test_wallet:
                db.query(WalletTransaction).filter(
                    WalletTransaction.wallet_id == test_wallet.id
                ).delete(synchronize_session=False)

                db.delete(test_wallet)

            test_tenant = db.get(Tenant, tenant_id)
            if test_tenant:
                db.delete(test_tenant)

            db.commit()
