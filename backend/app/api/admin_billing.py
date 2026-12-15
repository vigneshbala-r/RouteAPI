
from datetime import datetime, timedelta, timezone
from typing import Any
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy.orm import Session

from app.auth.security import get_platform_admin
from app.core.database import get_db
from app.models.identity import User, Tenant
from app.models.billing import BillingAudit, Wallet, WalletTransaction
from app.services.billing import (
    billing_summary,
    release_pending_reservation,
    settle_pending_reservation,
    transaction_rows,
    usage_report_rows,
)


router = APIRouter(
    prefix="/admin/billing",
    tags=["Admin - Billing"],
    dependencies=[Depends(get_platform_admin)],
)


@router.get("/summary/{days}")
def admin_billing_summary(
    days: int,
    db: Session = Depends(get_db),
):
    if days < 1 or days > 365:
        raise HTTPException(
            status_code=422,
            detail="'days' must be between 1 and 365",
        )
    tenant = db.query(Tenant).first()
    if not tenant:
        return {
            "period_days": days,
            "period_start": None,
            "period_end": None,
            "usage_records": 0,
            "input_tokens": 0,
            "output_tokens": 0,
            "total_tokens": 0,
            "total_cost_inr": "0.00000000",
            "credits_inr": "0.00000000",
            "debits_inr": "0.00000000",
            "balance_inr": "0.00000000",
            "reserved_balance_inr": "0.00000000",
            "available_balance_inr": "0.00000000",
        }

    summary = billing_summary(db, tenant_id=tenant.id, days=days)
    return summary


@router.get("/transactions")
def admin_billing_transactions(
    transaction_type: str | None = None,
    status: str | None = None,
    days: int = 30,
    db: Session = Depends(get_db),
):
    if days < 1 or days > 365:
        raise HTTPException(
            status_code=422,
            detail="'days' must be between 1 and 365",
        )
    from app.models.identity import Tenant
    tenant = db.query(Tenant).first()
    if not tenant:
        return {"items": [], "total": 0}

    start = datetime.now(timezone.utc) - timedelta(days=days)
    end = datetime.now(timezone.utc)
    items = transaction_rows(
        db,
        tenant_id=tenant.id,
        transaction_type=transaction_type,
        status=status,
        start=start,
        end=end,
    )
    return {
        "items": items,
        "total": len(items),
    }


@router.get("/usage-report")
def admin_usage_report(
    model_id: UUID | None = None,
    provider_id: UUID | None = None,
    days: int = 30,
    db: Session = Depends(get_db),
):
    if days < 1 or days > 365:
        raise HTTPException(
            status_code=422,
            detail="'days' must be between 1 and 365",
        )
    from app.models.identity import Tenant
    tenant = db.query(Tenant).first()
    if not tenant:
        return {"items": [], "total": 0}

    start = datetime.now(timezone.utc) - timedelta(days=days)
    end = datetime.now(timezone.utc)
    items = usage_report_rows(
        db,
        tenant_id=tenant.id,
        model_id=model_id,
        provider_id=provider_id,
        start=start,
        end=end,
    )
    return {
        "items": items,
        "total": len(items),
    }


@router.post("/reconcile-reservation")
def admin_reconcile_reservation(
    request_id: str,
    input_tokens: int,
    output_tokens: int,
    changed_by_user_id: UUID,
    db: Session = Depends(get_db),
    note: str | None = None,
):
    """Admin API to reconcile a retained reservation after unknown outcome."""
    try:
        uuid_request_id = UUID(request_id)
    except ValueError:
        raise HTTPException(status_code=422, detail="Invalid request_id format")

    result = settle_pending_reservation(
        db,
        uuid_request_id,
        input_tokens=input_tokens,
        output_tokens=output_tokens,
        changed_by_user_id=changed_by_user_id,
        note=note,
        provider_confirmed_success=True,
    )
    return result


@router.post("/release-reservation")
def admin_release_reservation(
    request_id: str,
    changed_by_user_id: UUID,
    db: Session = Depends(get_db),
    note: str | None = None,
    provider_confirmed_failed: bool = False,
):
    """Admin API to release a retained reservation after confirmed failure."""
    try:
        uuid_request_id = UUID(request_id)
    except ValueError:
        raise HTTPException(status_code=422, detail="Invalid request_id format")

    result = release_pending_reservation(
        db,
        uuid_request_id,
        changed_by_user_id=changed_by_user_id,
        note=note,
        provider_confirmed_failed=provider_confirmed_failed,
    )
    return result
