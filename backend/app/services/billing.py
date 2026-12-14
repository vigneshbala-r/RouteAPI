
from decimal import Decimal

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models.billing import Wallet, WalletTransaction


def reserve_wallet(
    db: Session,
    wallet: Wallet,
    reference_id: str,
    reserve_amount: Decimal,
) -> Decimal:
    """Reserve funds before calling the AI provider."""
    if reserve_amount <= Decimal("0"):
        raise ValueError("Invalid reservation amount")

    # Lock the wallet row to prevent concurrent overspending.
    locked_wallet = db.execute(
        select(Wallet)
        .where(Wallet.id == wallet.id)
        .with_for_update()
    ).scalar_one()

    available = locked_wallet.balance - locked_wallet.reserved_balance

    if available < reserve_amount:
        raise ValueError("Insufficient available wallet balance")

    locked_wallet.reserved_balance += reserve_amount

    reservation = WalletTransaction(
        wallet_id=locked_wallet.id,
        transaction_type="reservation",
        amount=reserve_amount,
        status="pending",
        reference_id=f"{reference_id}:reservation",
    )

    db.add(reservation)

    return reserve_amount


def settle_wallet(
    db: Session,
    wallet: Wallet,
    reservation: WalletTransaction,
    actual_cost: Decimal,
    reserved_amount: Decimal,
    reference_id: str,
) -> None:
    """Settle actual provider usage and release unused funds."""
    if actual_cost < Decimal("0"):
        raise ValueError("Invalid usage cost")

    if reservation.status != "pending":
        raise ValueError("Reservation is not pending")

    if reserved_amount <= Decimal("0"):
        raise ValueError("Invalid reserved amount")

    if actual_cost > reserved_amount:
        raise ValueError(
            "Actual cost exceeds reserved amount; manual reconciliation required"
        )

    if wallet.reserved_balance < reserved_amount:
        raise ValueError("Wallet reservation balance is inconsistent")

    if wallet.balance < actual_cost:
        raise ValueError("Insufficient wallet balance for settlement")

    wallet.balance -= actual_cost
    wallet.reserved_balance -= reserved_amount

    reservation.status = "completed"

    db.add(
        WalletTransaction(
            wallet_id=wallet.id,
            transaction_type="debit",
            amount=actual_cost,
            status="completed",
            reference_id=f"{reference_id}:debit",
        )
    )


def release_wallet(
    wallet: Wallet,
    reservation: WalletTransaction,
    reserved_amount: Decimal,
) -> None:
    """Release funds after a provider request fails."""
    if reservation.status != "pending":
        raise ValueError("Reservation is not pending")

    if reserved_amount <= Decimal("0"):
        raise ValueError("Invalid reserved amount")

    if wallet.reserved_balance < reserved_amount:
        raise ValueError("Wallet reservation balance is inconsistent")

    wallet.reserved_balance -= reserved_amount
    reservation.status = "released"
