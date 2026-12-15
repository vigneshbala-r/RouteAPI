
from typing import Any
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, status
from pydantic import SecretStr
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.auth.security import get_platform_admin
from app.core.database import get_db
from app.models.catalog import (
    Model,
    Provider,
    ProviderConfigAudit,
    ProviderModel,
)
from app.models.identity import User
from app.schemas.admin_catalog import (
    ModelCreate,
    ModelResponse,
    ModelUpdate,
    ProviderConfigAuditResponse,
    ProviderConnectivityResponse,
    ProviderCreate,
    ProviderResponse,
    ProviderSecretRotationRequest,
    ProviderUpdate,
    ProviderModelCreate,
    ProviderModelResponse,
)
from app.services.provider_admin import (
    apply_provider_secret,
    record_provider_audit,
)
from app.services.provider_connectivity import check_provider_connectivity
from app.services.provider_secrets import ProviderSecretError


def _secret_value(value: SecretStr | None) -> str | None:
    return value.get_secret_value() if value is not None else None


router = APIRouter(
    prefix="/admin/catalog",
    tags=["Admin - Model Catalogue"],
    dependencies=[Depends(get_platform_admin)],
)


# Providers

@router.post(
    "/providers",
    response_model=ProviderResponse,
    status_code=status.HTTP_201_CREATED,
)
def create_provider(
    payload: ProviderCreate,
    admin: User = Depends(get_platform_admin),
    db: Session = Depends(get_db),
):
    provider = Provider(
        name=payload.name,
        provider_type=payload.provider_type,
        base_url=payload.base_url,
    )

    try:
        secret_details = apply_provider_secret(
            provider,
            api_key=_secret_value(payload.api_key),
            api_key_env_var=payload.api_key_env_var,
        )
    except (ProviderSecretError, ValueError) as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc

    db.add(provider)
    try:
        db.flush()
        record_provider_audit(
            db,
            provider_id=provider.id,
            action="created",
            changed_by_user_id=admin.id,
            details={
                "name": provider.name,
                "provider_type": provider.provider_type,
                "base_url": provider.base_url,
                **secret_details,
            },
        )
        db.commit()
        db.refresh(provider)
    except IntegrityError as exc:
        db.rollback()
        raise HTTPException(
            status_code=409,
            detail="Provider name already exists",
        ) from exc

    return provider


@router.get("/providers", response_model=list[ProviderResponse])
def list_providers(db: Session = Depends(get_db)):
    return db.query(Provider).order_by(Provider.name.asc()).all()


@router.get("/providers/{provider_id}", response_model=ProviderResponse)
def get_provider(provider_id: UUID, db: Session = Depends(get_db)):
    provider = db.query(Provider).filter(Provider.id == provider_id).first()
    if not provider:
        raise HTTPException(status_code=404, detail="Provider not found")
    return provider


@router.patch(
    "/providers/{provider_id}",
    response_model=ProviderResponse,
)
def update_provider(
    provider_id: UUID,
    payload: ProviderUpdate,
    admin: User = Depends(get_platform_admin),
    db: Session = Depends(get_db),
):
    provider = db.query(Provider).filter(
        Provider.id == provider_id
    ).first()

    if not provider:
        raise HTTPException(status_code=404, detail="Provider not found")

    details: dict[str, Any] = {}
    data = payload.model_dump(exclude_unset=True, exclude={"api_key"})
    for field in ("name", "provider_type", "base_url", "is_active"):
        if field in data:
            details[field] = {"old": getattr(provider, field), "new": data[field]}
            setattr(provider, field, data[field])

    try:
        if _secret_value(payload.api_key) or payload.api_key_env_var:
            secret_details = apply_provider_secret(
                provider,
                api_key=_secret_value(payload.api_key),
                api_key_env_var=payload.api_key_env_var,
                rotate=True,
            )
            details["secret"] = secret_details
    except (ProviderSecretError, ValueError) as exc:
        db.rollback()
        raise HTTPException(status_code=422, detail=str(exc)) from exc

    try:
        record_provider_audit(
            db,
            provider_id=provider.id,
            action="updated",
            changed_by_user_id=admin.id,
            details=details,
        )
        db.commit()
        db.refresh(provider)
    except IntegrityError as exc:
        db.rollback()
        raise HTTPException(
            status_code=409,
            detail="Provider name already exists",
        ) from exc

    return provider


@router.post(
    "/providers/{provider_id}/deactivate",
    response_model=ProviderResponse,
)
def deactivate_provider(
    provider_id: UUID,
    admin: User = Depends(get_platform_admin),
    db: Session = Depends(get_db),
):
    provider = db.query(Provider).filter(Provider.id == provider_id).first()
    if not provider:
        raise HTTPException(status_code=404, detail="Provider not found")

    previous_active = provider.is_active
    provider.is_active = False
    record_provider_audit(
        db,
        provider_id=provider.id,
        action="deactivated",
        changed_by_user_id=admin.id,
        details={"is_active": {"old": previous_active, "new": False}},
    )
    db.commit()
    db.refresh(provider)
    return provider


@router.post(
    "/providers/{provider_id}/rotate-secret",
    response_model=ProviderResponse,
)
def rotate_provider_secret(
    provider_id: UUID,
    payload: ProviderSecretRotationRequest,
    admin: User = Depends(get_platform_admin),
    db: Session = Depends(get_db),
):
    provider = db.query(Provider).filter(Provider.id == provider_id).first()
    if not provider:
        raise HTTPException(status_code=404, detail="Provider not found")

    try:
        secret_details = apply_provider_secret(
            provider,
            api_key=_secret_value(payload.api_key),
            api_key_env_var=payload.api_key_env_var,
            rotate=True,
        )
    except (ProviderSecretError, ValueError) as exc:
        db.rollback()
        raise HTTPException(status_code=422, detail=str(exc)) from exc

    record_provider_audit(
        db,
        provider_id=provider.id,
        action="secret_rotated",
        changed_by_user_id=admin.id,
        details=secret_details,
    )
    db.commit()
    db.refresh(provider)
    return provider


@router.post(
    "/providers/{provider_id}/connectivity-check",
    response_model=ProviderConnectivityResponse,
)
async def provider_connectivity_check(
    provider_id: UUID,
    admin: User = Depends(get_platform_admin),
    db: Session = Depends(get_db),
):
    provider = db.query(Provider).filter(Provider.id == provider_id).first()
    if not provider:
        raise HTTPException(status_code=404, detail="Provider not found")

    result = await check_provider_connectivity(provider)
    record_provider_audit(
        db,
        provider_id=provider.id,
        action="connectivity_checked",
        changed_by_user_id=admin.id,
        details=result.audit_dict(),
    )
    db.commit()
    return result.response_dict()


@router.get(
    "/providers/{provider_id}/audit",
    response_model=list[ProviderConfigAuditResponse],
)
def provider_config_audit(
    provider_id: UUID,
    db: Session = Depends(get_db),
):
    provider = db.query(Provider).filter(Provider.id == provider_id).first()
    if not provider:
        raise HTTPException(status_code=404, detail="Provider not found")

    return (
        db.query(ProviderConfigAudit)
        .filter(ProviderConfigAudit.provider_id == provider_id)
        .order_by(ProviderConfigAudit.created_at.desc())
        .all()
    )


# Models

@router.post(
    "/models",
    response_model=ModelResponse,
    status_code=status.HTTP_201_CREATED,
)
def create_model(
    payload: ModelCreate,
    db: Session = Depends(get_db),
):
    model = Model(**payload.model_dump())
    db.add(model)

    try:
        db.commit()
        db.refresh(model)
    except IntegrityError:
        db.rollback()
        raise HTTPException(
            status_code=409,
            detail="Model name already exists",
        )

    return model


@router.get("/models", response_model=list[ModelResponse])
def list_all_models(db: Session = Depends(get_db)):
    return db.query(Model).order_by(Model.name.asc()).all()


@router.patch(
    "/models/{model_id}",
    response_model=ModelResponse,
)
def update_model(
    model_id: UUID,
    payload: ModelUpdate,
    db: Session = Depends(get_db),
):
    model = db.query(Model).filter(
        Model.id == model_id
    ).first()

    if not model:
        raise HTTPException(status_code=404, detail="Model not found")

    for field, value in payload.model_dump(exclude_unset=True).items():
        setattr(model, field, value)

    db.commit()
    db.refresh(model)

    return model


# Provider-model mappings

@router.post(
    "/provider-models",
    response_model=ProviderModelResponse,
    status_code=status.HTTP_201_CREATED,
)
def create_provider_model(
    payload: ProviderModelCreate,
    db: Session = Depends(get_db),
):
    provider = db.query(Provider).filter(
        Provider.id == payload.provider_id,
        Provider.is_active.is_(True),
    ).first()

    if not provider:
        raise HTTPException(
            status_code=404,
            detail="Active provider not found",
        )

    model = db.query(Model).filter(
        Model.id == payload.model_id,
        Model.is_active.is_(True),
    ).first()

    if not model:
        raise HTTPException(
            status_code=404,
            detail="Active model not found",
        )

    mapping = ProviderModel(**payload.model_dump())
    db.add(mapping)

    try:
        db.commit()
        db.refresh(mapping)
    except IntegrityError:
        db.rollback()
        raise HTTPException(
            status_code=409,
            detail="Provider-model mapping already exists",
        )

    return mapping


@router.get(
    "/provider-models",
    response_model=list[ProviderModelResponse],
)
def list_provider_models(db: Session = Depends(get_db)):
    return db.query(ProviderModel).order_by(
        ProviderModel.priority.asc()
    ).all()
