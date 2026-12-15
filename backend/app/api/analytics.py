from decimal import Decimal

from fastapi import APIRouter, Depends
from sqlalchemy import case, func
from sqlalchemy.orm import Session

from app.auth.api_keys import get_current_tenant
from app.core.database import get_db
from app.models.billing import Wallet, WalletTransaction
from app.models.catalog import Model
from app.models.gateway import GatewayRequest, UsageRecord
from app.models.identity import ApiKey


router = APIRouter(prefix="/analytics", tags=["Analytics"])


def get_usage_subquery(db: Session):
    """Aggregate usage per request to avoid duplicate request counts."""
    return (
        db.query(
            UsageRecord.request_id.label("request_id"),
            func.sum(UsageRecord.input_tokens).label("input_tokens"),
            func.sum(UsageRecord.output_tokens).label("output_tokens"),
            func.sum(UsageRecord.total_cost).label("total_cost"),
        )
        .group_by(UsageRecord.request_id)
        .subquery()
    )


@router.get("/overview")
def get_analytics_overview(
    api_key: ApiKey = Depends(get_current_tenant),
    db: Session = Depends(get_db),
):
    tenant_id = api_key.tenant_id

    request_stats = (
        db.query(
            func.count(GatewayRequest.id).label("total_requests"),
            func.sum(
                case((GatewayRequest.status == "success", 1), else_=0)
            ).label("successful_requests"),
            func.sum(
                case((GatewayRequest.status == "failed", 1), else_=0)
            ).label("failed_requests"),
            func.sum(
                case((GatewayRequest.status == "unknown", 1), else_=0)
            ).label("unknown_requests"),
            func.sum(
                case((GatewayRequest.status == "pending", 1), else_=0)
            ).label("pending_requests"),
        )
        .filter(GatewayRequest.tenant_id == tenant_id)
        .one()
    )

    usage_stats = (
        db.query(
            func.coalesce(
                func.sum(UsageRecord.input_tokens), 0
            ).label("input_tokens"),
            func.coalesce(
                func.sum(UsageRecord.output_tokens), 0
            ).label("output_tokens"),
            func.coalesce(
                func.sum(UsageRecord.total_cost), Decimal("0")
            ).label("total_cost"),
        )
        .join(
            GatewayRequest,
            GatewayRequest.id == UsageRecord.request_id,
        )
        .filter(GatewayRequest.tenant_id == tenant_id)
        .one()
    )

    wallet_spending = (
        db.query(
            func.coalesce(
                func.sum(WalletTransaction.amount),
                Decimal("0"),
            )
        )
        .join(Wallet, Wallet.id == WalletTransaction.wallet_id)
        .filter(
            Wallet.tenant_id == tenant_id,
            WalletTransaction.transaction_type == "debit",
            WalletTransaction.status == "completed",
        )
        .scalar()
    )

    input_tokens = int(usage_stats.input_tokens or 0)
    output_tokens = int(usage_stats.output_tokens or 0)

    return {
        "total_requests": int(request_stats.total_requests or 0),
        "successful_requests": int(request_stats.successful_requests or 0),
        "failed_requests": int(request_stats.failed_requests or 0),
        "unknown_requests": int(request_stats.unknown_requests or 0),
        "pending_requests": int(request_stats.pending_requests or 0),
        "total_input_tokens": input_tokens,
        "total_output_tokens": output_tokens,
        "total_tokens": input_tokens + output_tokens,
        "total_cost_inr": str(usage_stats.total_cost or Decimal("0")),
        "wallet_spending_inr": str(wallet_spending or Decimal("0")),
    }


@router.get("/models")
def get_model_analytics(
    api_key: ApiKey = Depends(get_current_tenant),
    db: Session = Depends(get_db),
):
    usage = get_usage_subquery(db)

    rows = (
        db.query(
            Model.id,
            Model.name,
            Model.display_name,
            func.count(GatewayRequest.id).label("total_requests"),
            func.sum(
                case((GatewayRequest.status == "success", 1), else_=0)
            ).label("successful_requests"),
            func.coalesce(
                func.sum(usage.c.input_tokens), 0
            ).label("input_tokens"),
            func.coalesce(
                func.sum(usage.c.output_tokens), 0
            ).label("output_tokens"),
            func.coalesce(
                func.sum(usage.c.total_cost), Decimal("0")
            ).label("total_cost"),
        )
        .join(Model, Model.id == GatewayRequest.model_id)
        .outerjoin(usage, usage.c.request_id == GatewayRequest.id)
        .filter(GatewayRequest.tenant_id == api_key.tenant_id)
        .group_by(Model.id, Model.name, Model.display_name)
        .order_by(func.count(GatewayRequest.id).desc())
        .all()
    )

    return {
        "models": [
            {
                "model_id": str(row.id),
                "model": row.name,
                "display_name": row.display_name,
                "total_requests": int(row.total_requests or 0),
                "successful_requests": int(row.successful_requests or 0),
                "input_tokens": int(row.input_tokens or 0),
                "output_tokens": int(row.output_tokens or 0),
                "total_tokens": int(
                    (row.input_tokens or 0) + (row.output_tokens or 0)
                ),
                "total_cost_inr": str(row.total_cost or Decimal("0")),
            }
            for row in rows
        ]
    }


@router.get("/daily")
def get_daily_analytics(
    api_key: ApiKey = Depends(get_current_tenant),
    db: Session = Depends(get_db),
):
    usage = get_usage_subquery(db)
    request_date = func.date(GatewayRequest.created_at)

    rows = (
        db.query(
            request_date.label("date"),
            func.count(GatewayRequest.id).label("total_requests"),
            func.sum(
                case((GatewayRequest.status == "success", 1), else_=0)
            ).label("successful_requests"),
            func.sum(
                case((GatewayRequest.status == "failed", 1), else_=0)
            ).label("failed_requests"),
            func.sum(
                case((GatewayRequest.status == "unknown", 1), else_=0)
            ).label("unknown_requests"),
            func.coalesce(
                func.sum(usage.c.input_tokens), 0
            ).label("input_tokens"),
            func.coalesce(
                func.sum(usage.c.output_tokens), 0
            ).label("output_tokens"),
            func.coalesce(
                func.sum(usage.c.total_cost), Decimal("0")
            ).label("total_cost"),
        )
        .outerjoin(usage, usage.c.request_id == GatewayRequest.id)
        .filter(GatewayRequest.tenant_id == api_key.tenant_id)
        .group_by(request_date)
        .order_by(request_date.desc())
        .all()
    )

    return {
        "daily_usage": [
            {
                "date": row.date,
                "total_requests": int(row.total_requests or 0),
                "successful_requests": int(row.successful_requests or 0),
                "failed_requests": int(row.failed_requests or 0),
                "unknown_requests": int(row.unknown_requests or 0),
                "input_tokens": int(row.input_tokens or 0),
                "output_tokens": int(row.output_tokens or 0),
                "total_tokens": int(
                    (row.input_tokens or 0) + (row.output_tokens or 0)
                ),
                "total_cost_inr": str(row.total_cost or Decimal("0")),
            }
            for row in rows
        ]
    }
