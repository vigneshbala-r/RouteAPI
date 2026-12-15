from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy.orm import Session

from app.auth.security import get_platform_admin
from app.core.database import get_db
from app.models.catalog import Provider
from app.models.provider_health import ProviderHealth
from app.schemas.admin_provider_health import ProviderHealthResponse

router = APIRouter(
    prefix="/admin/provider-health",
    tags=["Admin - Provider Health"],
    dependencies=[Depends(get_platform_admin)],
)


@router.get("", response_model=list[ProviderHealthResponse])
def list_provider_health(db: Session = Depends(get_db)):
    rows = (
        db.query(ProviderHealth, Provider.name)
        .join(Provider, Provider.id == ProviderHealth.provider_id)
        .order_by(Provider.name.asc())
        .all()
    )

    return [
        ProviderHealthResponse(
            provider_id=health.provider_id,
            provider_name=provider_name,
            circuit_state=health.circuit_state,
            failure_count=health.failure_count,
            success_count=health.success_count,
            generation=health.generation,
            opened_at=health.opened_at,
            last_failure_at=health.last_failure_at,
            next_attempt_at=health.next_attempt_at,
            probe_started_at=health.probe_started_at,
            updated_at=health.updated_at,
        )
        for health, provider_name in rows
    ]


@router.get("/{provider_id}", response_model=ProviderHealthResponse)
def get_provider_health(
    provider_id: UUID,
    db: Session = Depends(get_db),
):
    row = (
        db.query(ProviderHealth, Provider.name)
        .join(Provider, Provider.id == ProviderHealth.provider_id)
        .filter(ProviderHealth.provider_id == provider_id)
        .first()
    )

    if not row:
        # Return default/closed view if provider exists but has no health row yet.
        provider = db.query(Provider).filter(Provider.id == provider_id).first()
        if not provider:
            raise HTTPException(status_code=404, detail="Provider not found")

        raise HTTPException(
            status_code=404,
            detail="Provider health record not found (provider has no health events yet)",
        )

    health, provider_name = row
    return ProviderHealthResponse(
        provider_id=health.provider_id,
        provider_name=provider_name,
        circuit_state=health.circuit_state,
        failure_count=health.failure_count,
        success_count=health.success_count,
        generation=health.generation,
        opened_at=health.opened_at,
        last_failure_at=health.last_failure_at,
        next_attempt_at=health.next_attempt_at,
        probe_started_at=health.probe_started_at,
        updated_at=health.updated_at,
    )
