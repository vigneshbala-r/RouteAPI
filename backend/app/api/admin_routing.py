
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.auth.security import get_platform_admin
from app.core.database import get_db
from app.models.catalog import Model, Provider, ProviderModel
from app.models.identity import Tenant
from app.models.routing import RoutingPolicy, RoutingPolicyModel
from app.schemas.admin_routing import (
    RoutingPolicyCreate,
    RoutingPolicyUpdate,
    RoutingPolicyResponse,
    RoutingPolicyModelCreate,
    RoutingPolicyModelUpdate,
    RoutingPolicyModelResponse,
)


router = APIRouter(
    prefix="/admin/routing",
    tags=["Admin - Routing"],
    dependencies=[Depends(get_platform_admin)],
)


# Routing policies


@router.post(
    "/policies",
    response_model=RoutingPolicyResponse,
    status_code=status.HTTP_201_CREATED,
)
def create_routing_policy(
    payload: RoutingPolicyCreate,
    db: Session = Depends(get_db),
):
    if payload.tenant_id is not None:
        tenant = db.query(Tenant).filter(
            Tenant.id == payload.tenant_id,
            Tenant.is_active.is_(True),
        ).first()

        if not tenant:
            raise HTTPException(
                status_code=404,
                detail="Active tenant not found",
            )

    policy = RoutingPolicy(**payload.model_dump())
    db.add(policy)

    try:
        db.commit()
        db.refresh(policy)
    except IntegrityError:
        db.rollback()
        raise HTTPException(
            status_code=409,
            detail="An active routing policy already exists for this tenant or globally",
        )

    return policy


@router.get(
    "/policies",
    response_model=list[RoutingPolicyResponse],
)
def list_routing_policies(db: Session = Depends(get_db)):
    return db.query(RoutingPolicy).order_by(
        RoutingPolicy.name.asc()
    ).all()


@router.get(
    "/policies/{policy_id}",
    response_model=RoutingPolicyResponse,
)
def get_routing_policy(
    policy_id: UUID,
    db: Session = Depends(get_db),
):
    policy = db.query(RoutingPolicy).filter(
        RoutingPolicy.id == policy_id
    ).first()

    if not policy:
        raise HTTPException(
            status_code=404,
            detail="Routing policy not found",
        )

    return policy


@router.patch(
    "/policies/{policy_id}",
    response_model=RoutingPolicyResponse,
)
def update_routing_policy(
    policy_id: UUID,
    payload: RoutingPolicyUpdate,
    db: Session = Depends(get_db),
):
    policy = db.query(RoutingPolicy).filter(
        RoutingPolicy.id == policy_id
    ).first()

    if not policy:
        raise HTTPException(
            status_code=404,
            detail="Routing policy not found",
        )

    for field, value in payload.model_dump(exclude_unset=True).items():
        setattr(policy, field, value)

    try:
        db.commit()
        db.refresh(policy)
    except IntegrityError:
        db.rollback()
        raise HTTPException(
            status_code=409,
            detail="An active routing policy already exists for this tenant or globally",
        )

    return policy


# Provider-model mappings within routing policies


@router.post(
    "/policies/{policy_id}/models",
    response_model=RoutingPolicyModelResponse,
    status_code=status.HTTP_201_CREATED,
)
def add_routing_policy_model(
    policy_id: UUID,
    payload: RoutingPolicyModelCreate,
    db: Session = Depends(get_db),
):
    policy = db.query(RoutingPolicy).filter(
        RoutingPolicy.id == policy_id
    ).first()

    if not policy:
        raise HTTPException(
            status_code=404,
            detail="Routing policy not found",
        )

    provider_model = (
        db.query(ProviderModel)
        .join(Provider, Provider.id == ProviderModel.provider_id)
        .join(Model, Model.id == ProviderModel.model_id)
        .filter(
            ProviderModel.id == payload.provider_model_id,
            ProviderModel.is_active.is_(True),
            Provider.is_active.is_(True),
            Model.is_active.is_(True),
        )
        .first()
    )

    if not provider_model:
        raise HTTPException(
            status_code=404,
            detail="Active provider-model mapping not found",
        )

    mapping = RoutingPolicyModel(
        routing_policy_id=policy_id,
        **payload.model_dump(),
    )

    db.add(mapping)

    try:
        db.commit()
        db.refresh(mapping)
    except IntegrityError:
        db.rollback()
        raise HTTPException(
            status_code=409,
            detail="Provider-model mapping already exists in this routing policy",
        )

    return mapping


@router.get(
    "/policies/{policy_id}/models",
    response_model=list[RoutingPolicyModelResponse],
)
def list_routing_policy_models(
    policy_id: UUID,
    db: Session = Depends(get_db),
):
    policy = db.query(RoutingPolicy).filter(
        RoutingPolicy.id == policy_id
    ).first()

    if not policy:
        raise HTTPException(
            status_code=404,
            detail="Routing policy not found",
        )

    return (
        db.query(RoutingPolicyModel)
        .filter(RoutingPolicyModel.routing_policy_id == policy_id)
        .order_by(
            RoutingPolicyModel.priority.asc(),
            RoutingPolicyModel.id.asc(),
        )
        .all()
    )


@router.patch(
    "/policies/{policy_id}/models/{mapping_id}",
    response_model=RoutingPolicyModelResponse,
)
def update_routing_policy_model(
    policy_id: UUID,
    mapping_id: UUID,
    payload: RoutingPolicyModelUpdate,
    db: Session = Depends(get_db),
):
    mapping = db.query(RoutingPolicyModel).filter(
        RoutingPolicyModel.id == mapping_id,
        RoutingPolicyModel.routing_policy_id == policy_id,
    ).first()

    if not mapping:
        raise HTTPException(
            status_code=404,
            detail="Routing policy model mapping not found",
        )

    for field, value in payload.model_dump(exclude_unset=True).items():
        setattr(mapping, field, value)

    try:
        db.commit()
        db.refresh(mapping)
    except IntegrityError:
        db.rollback()
        raise HTTPException(
            status_code=409,
            detail="Routing policy model mapping conflicts with an existing record",
        )

    return mapping


@router.delete(
    "/policies/{policy_id}/models/{mapping_id}",
    status_code=status.HTTP_204_NO_CONTENT,
)
def delete_routing_policy_model(
    policy_id: UUID,
    mapping_id: UUID,
    db: Session = Depends(get_db),
):
    mapping = db.query(RoutingPolicyModel).filter(
        RoutingPolicyModel.id == mapping_id,
        RoutingPolicyModel.routing_policy_id == policy_id,
    ).first()

    if not mapping:
        raise HTTPException(
            status_code=404,
            detail="Routing policy model mapping not found",
        )

    db.delete(mapping)
    db.commit()
