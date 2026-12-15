
from __future__ import annotations

from datetime import datetime, timedelta, timezone
from decimal import Decimal
from typing import Any
from uuid import UUID

from sqlalchemy import or_, select
from sqlalchemy.orm import Session

from app.models.billing import BillingAudit, Wallet, WalletTransaction
from app.models.catalog import Model, Provider, ProviderModel
from app.models.gateway import (
    GatewayRequest,
    ProviderAttempt,
    UsageRecord,
)
from app.services.pricing import (
    calculate_cost,
    quantize_cost,
    validate_token_counts,
)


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
        .execution_options(populate_existing=True)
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


def record_billing_audit(
    db: Session,
    *,
    tenant_id: UUID | None,
    action: str,
    details: dict[str, Any],
    wallet_id: UUID | None = None,
    reference_id: str | None = None,
    changed_by_user_id: UUID | None = None,
) -> BillingAudit:
    audit = BillingAudit(
        tenant_id=tenant_id,
        wallet_id=wallet_id,
        reference_id=reference_id,
        action=action,
        details=details,
        changed_by_user_id=changed_by_user_id,
    )
    db.add(audit)
    db.flush()
    return audit


def credit_wallet(
    db: Session,
    wallet: Wallet,
    amount: Decimal,
    reference_id: str,
    *,
    description: str | None = None,
    changed_by_user_id: UUID | None = None,
) -> tuple[WalletTransaction, bool]:
    """Idempotently credit a wallet. Returns (transaction, created)."""
    amount = quantize_cost(amount)
    if amount <= Decimal("0"):
        raise ValueError("Credit amount must be greater than zero")
    if not reference_id.strip():
        raise ValueError("Credit reference_id is required")

    credit_reference = f"credit:{reference_id.strip()}"
    existing = (
        db.query(WalletTransaction)
        .filter(WalletTransaction.reference_id == credit_reference)
        .first()
    )
    if existing:
        if (
            existing.wallet_id != wallet.id
            or quantize_cost(existing.amount) != amount
        ):
            raise ValueError("Credit reference_id was already used with different details")
        return existing, False

    locked_wallet = db.execute(
        select(Wallet)
        .where(Wallet.id == wallet.id)
        .with_for_update()
        .execution_options(populate_existing=True)
    ).scalar_one()

    locked_wallet.balance = quantize_cost(locked_wallet.balance + amount)

    transaction = WalletTransaction(
        wallet_id=locked_wallet.id,
        transaction_type="credit",
        amount=amount,
        status="completed",
        reference_id=credit_reference,
        description=description,
        created_by_user_id=changed_by_user_id,
        details={"source": "admin"},
    )
    db.add(transaction)
    db.flush()

    return transaction, True


def find_reservation(
    db: Session,
    request_id: UUID,
    *,
    for_update: bool = False,
) -> WalletTransaction | None:
    query = db.query(WalletTransaction).filter(
        WalletTransaction.reference_id == f"{request_id}:reservation"
    )
    if for_update:
        query = query.with_for_update()
    return query.first()


def _latest_provider_attempt(
    db: Session,
    request_id: UUID,
) -> ProviderAttempt | None:
    return (
        db.query(ProviderAttempt)
        .filter(ProviderAttempt.request_id == request_id)
        .order_by(ProviderAttempt.created_at.desc())
        .first()
    )


def _provider_model_name(
    db: Session,
    provider_id: UUID | None,
    model_id: UUID | None,
) -> str | None:
    if not provider_id or not model_id:
        return None
    mapping = (
        db.query(ProviderModel)
        .filter(
            ProviderModel.provider_id == provider_id,
            ProviderModel.model_id == model_id,
        )
        .order_by(ProviderModel.priority.asc())
        .first()
    )
    return mapping.provider_model_name if mapping else None


def list_pending_reservations(
    db: Session,
    *,
    tenant_id: UUID | None = None,
    limit: int = 50,
    offset: int = 0,
) -> tuple[list[dict[str, Any]], int]:
    """List gateway requests whose provider outcome still needs reconciliation."""
    reservations = (
        db.query(WalletTransaction)
        .filter(
            WalletTransaction.transaction_type == "reservation",
            WalletTransaction.status == "pending",
        )
        .all()
    )

    request_ids: list[UUID] = []
    reservation_by_request: dict[UUID, WalletTransaction] = {}
    for reservation in reservations:
        raw_request_id = reservation.reference_id.split(":", 1)[0]
        try:
            request_id = UUID(raw_request_id)
        except (ValueError, AttributeError):
            continue
        reservation_by_request[request_id] = reservation
        request_ids.append(request_id)

    if not request_ids:
        return [], 0

    query = (
        db.query(GatewayRequest)
        .filter(
            GatewayRequest.id.in_(request_ids),
            GatewayRequest.status.in_(["pending", "unknown"]),
        )
    )
    if tenant_id is not None:
        query = query.filter(GatewayRequest.tenant_id == tenant_id)

    rows = query.order_by(GatewayRequest.created_at.desc()).all()
    total = len(rows)
    rows = rows[offset : offset + limit]

    items = []
    for row in rows:
        reservation = reservation_by_request[row.id]
        items.append(
            {
                "request_id": row.id,
                "tenant_id": row.tenant_id,
                "status": row.status,
                "model_id": row.model_id,
                "estimated_input_tokens": row.estimated_input_tokens,
                "estimated_output_tokens": row.estimated_output_tokens,
                "estimated_cost": (
                    str(row.estimated_cost) if row.estimated_cost is not None else None
                ),
                "reserved_amount": str(reservation.amount),
                "reservation_reference": reservation.reference_id,
                "created_at": row.created_at,
            }
        )
    return items, total


def settle_pending_reservation(
    db: Session,
    request_id: UUID,
    *,
    input_tokens: int,
    output_tokens: int,
    changed_by_user_id: UUID | None = None,
    note: str | None = None,
    provider_confirmed_success: bool = False,
) -> dict[str, Any]:
    """Settle a retained reservation after the provider outcome is confirmed."""
    validate_token_counts(input_tokens, output_tokens)
    if not provider_confirmed_success:
        raise ValueError("Confirmation of provider success is required")

    gateway_request = (
        db.query(GatewayRequest)
        .filter(GatewayRequest.id == request_id)
        .with_for_update()
        .one_or_none()
    )
    if not gateway_request:
        raise LookupError("Gateway request not found")
    if gateway_request.status not in ("pending", "unknown"):
        raise ValueError("Gateway request is not awaiting reconciliation")

    existing_usage = (
        db.query(UsageRecord)
        .filter(UsageRecord.request_id == request_id)
        .first()
    )
    if existing_usage:
        raise ValueError("Usage has already been recorded for this request")

    reservation = find_reservation(db, request_id, for_update=True)
    if not reservation or reservation.status != "pending":
        raise ValueError("No pending reservation exists for this request")

    wallet = (
        db.query(Wallet)
        .filter(Wallet.tenant_id == gateway_request.tenant_id)
        .with_for_update()
        .one_or_none()
    )
    if not wallet:
        raise LookupError("Wallet not found")

    model = db.get(Model, gateway_request.model_id)
    if not model:
        raise LookupError("Model not found")

    input_price = (
        gateway_request.input_price_snapshot
        if gateway_request.input_price_snapshot is not None
        else model.input_price
    )
    output_price = (
        gateway_request.output_price_snapshot
        if gateway_request.output_price_snapshot is not None
        else model.output_price
    )
    total_cost = calculate_cost(
        input_tokens,
        output_tokens,
        Decimal(str(input_price)),
        Decimal(str(output_price)),
    )

    settle_wallet(
        db,
        wallet,
        reservation,
        total_cost,
        reservation.amount,
        str(request_id),
    )

    previous_status = gateway_request.status

    attempt = _latest_provider_attempt(db, request_id)
    if attempt and attempt.status in ("pending", "unknown"):
        attempt.status = "success"

    usage = UsageRecord(
        request_id=request_id,
        tenant_id=gateway_request.tenant_id,
        api_key_id=gateway_request.api_key_id,
        model_id=gateway_request.model_id,
        provider_id=attempt.provider_id if attempt else None,
        provider_model_name=_provider_model_name(
            db,
            attempt.provider_id if attempt else None,
            gateway_request.model_id,
        ),
        input_tokens=input_tokens,
        output_tokens=output_tokens,
        input_price=Decimal(str(input_price)),
        output_price=Decimal(str(output_price)),
        total_cost=total_cost,
        currency=wallet.currency,
        settlement_status="settled",
    )
    db.add(usage)

    gateway_request.status = "success"

    record_billing_audit(
        db,
        tenant_id=gateway_request.tenant_id,
        wallet_id=wallet.id,
        reference_id=str(request_id),
        action="reservation_settled",
        changed_by_user_id=changed_by_user_id,
        details={
            "input_tokens": input_tokens,
            "output_tokens": output_tokens,
            "total_cost": str(total_cost),
            "reserved_amount": str(reservation.amount),
            "previous_status": previous_status,
            "note": note,
        },
    )
    db.flush()

    return {
        "request_id": str(request_id),
        "usage_record_id": str(usage.id),
        "input_tokens": input_tokens,
        "output_tokens": output_tokens,
        "total_cost_inr": str(total_cost),
        "balance": str(wallet.balance),
        "reserved_balance": str(wallet.reserved_balance),
        "created": True,
    }


def release_pending_reservation(
    db: Session,
    request_id: UUID,
    *,
    changed_by_user_id: UUID | None = None,
    note: str | None = None,
    provider_confirmed_failed: bool = False,
) -> dict[str, Any]:
    """Release a retained reservation after the provider failure is confirmed."""
    if not provider_confirmed_failed:
        raise ValueError("Confirmation that the provider did not succeed is required")

    gateway_request = (
        db.query(GatewayRequest)
        .filter(GatewayRequest.id == request_id)
        .with_for_update()
        .one_or_none()
    )
    if not gateway_request:
        raise LookupError("Gateway request not found")
    if gateway_request.status not in ("pending", "unknown"):
        raise ValueError("Gateway request is not awaiting reconciliation")

    reservation = find_reservation(db, request_id, for_update=True)
    if not reservation or reservation.status != "pending":
        raise ValueError("No pending reservation exists for this request")

    wallet = (
        db.query(Wallet)
        .filter(Wallet.tenant_id == gateway_request.tenant_id)
        .with_for_update()
        .one_or_none()
    )
    if not wallet:
        raise LookupError("Wallet not found")

    previous_status = gateway_request.status

    release_wallet(wallet, reservation, reservation.amount)
    gateway_request.status = "failed"

    attempt = _latest_provider_attempt(db, request_id)
    if attempt and attempt.status in ("pending", "unknown"):
        attempt.status = "failed"
        attempt.error_message = (
            note[:1000] if note else "Released after manual reconciliation"
        )

    record_billing_audit(
        db,
        tenant_id=gateway_request.tenant_id,
        wallet_id=wallet.id,
        reference_id=str(request_id),
        action="reservation_released",
        changed_by_user_id=changed_by_user_id,
        details={
            "released_amount": str(reservation.amount),
            "previous_status": previous_status,
            "note": note,
        },
    )
    db.flush()

    return {
        "request_id": str(request_id),
        "released_amount": str(reservation.amount),
        "balance": str(wallet.balance),
        "reserved_balance": str(wallet.reserved_balance),
        "created": True,
    }


def usage_report_rows(
    db: Session,
    *,
    tenant_id: UUID,
    model_id: UUID | None = None,
    provider_id: UUID | None = None,
    start: datetime | None = None,
    end: datetime | None = None,
) -> list[UsageRecord]:
    query = (
        db.query(UsageRecord)
        .outerjoin(
            GatewayRequest,
            GatewayRequest.id == UsageRecord.request_id,
        )
        .filter(
            or_(
                UsageRecord.tenant_id == tenant_id,
                GatewayRequest.tenant_id == tenant_id,
            )
        )
    )
    if model_id is not None:
        query = query.filter(
            or_(
                UsageRecord.model_id == model_id,
                GatewayRequest.model_id == model_id,
            )
        )
    if provider_id is not None:
        query = query.filter(UsageRecord.provider_id == provider_id)
    if start is not None:
        query = query.filter(UsageRecord.created_at >= start)
    if end is not None:
        query = query.filter(UsageRecord.created_at <= end)

    return query.order_by(UsageRecord.created_at.desc()).all()


def transaction_rows(
    db: Session,
    *,
    tenant_id: UUID,
    transaction_type: str | None = None,
    status: str | None = None,
    start: datetime | None = None,
    end: datetime | None = None,
) -> list[WalletTransaction]:
    query = (
        db.query(WalletTransaction)
        .join(Wallet, Wallet.id == WalletTransaction.wallet_id)
        .filter(Wallet.tenant_id == tenant_id)
    )
    if transaction_type:
        query = query.filter(
            WalletTransaction.transaction_type == transaction_type
        )
    if status:
        query = query.filter(WalletTransaction.status == status)
    if start is not None:
        query = query.filter(WalletTransaction.created_at >= start)
    if end is not None:
        query = query.filter(WalletTransaction.created_at <= end)

    return query.order_by(WalletTransaction.created_at.desc()).all()


def billing_summary(
    db: Session,
    *,
    tenant_id: UUID,
    days: int,
) -> dict[str, Any]:
    end = datetime.now(timezone.utc)
    start = end - timedelta(days=days)

    wallet = (
        db.query(Wallet).filter(Wallet.tenant_id == tenant_id).one_or_none()
    )
    usage = usage_report_rows(
        db,
        tenant_id=tenant_id,
        start=start,
        end=end,
    )
    transactions = transaction_rows(
        db,
        tenant_id=tenant_id,
        start=start,
        end=end,
    )

    input_tokens = sum(record.input_tokens for record in usage)
    output_tokens = sum(record.output_tokens for record in usage)
    total_cost = sum(
        (record.total_cost for record in usage),
        Decimal("0"),
    )
    credits = sum(
        (
            tx.amount
            for tx in transactions
            if tx.transaction_type == "credit" and tx.status == "completed"
        ),
        Decimal("0"),
    )
    debits = sum(
        (
            tx.amount
            for tx in transactions
            if tx.transaction_type == "debit" and tx.status == "completed"
        ),
        Decimal("0"),
    )

    return {
        "period_days": days,
        "period_start": start,
        "period_end": end,
        "usage_records": len(usage),
        "input_tokens": input_tokens,
        "output_tokens": output_tokens,
        "total_tokens": input_tokens + output_tokens,
        "total_cost_inr": str(quantize_cost(total_cost)),
        "credits_inr": str(quantize_cost(credits)),
        "debits_inr": str(quantize_cost(debits)),
        "balance_inr": str(wallet.balance) if wallet else "0.00000000",
        "reserved_balance_inr": (
            str(wallet.reserved_balance) if wallet else "0.00000000"
        ),
        "available_balance_inr": (
            str(wallet.balance - wallet.reserved_balance) if wallet else "0.00000000"
        ),
    }
