from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy.orm import Session

from app.auth.security import get_platform_admin
from app.core.database import get_db
from app.models.rate_limit import RateLimitPolicy
from app.schemas.admin_rate_limits import (
    RateLimitPolicyCreate,
    RateLimitPolicyResponse,
    RateLimitPolicyUpdate,
)

router = APIRouter(
    prefix="/admin/rate-limits",
    tags=["Admin - Rate Limits"],
    dependencies=[Depends(get_platform_admin)],
)


@router.post("", response_model=RateLimitPolicyResponse, status_code=status.HTTP_201_CREATED)
def create_rate_limit_policy(payload: RateLimitPolicyCreate, db: Session = Depends(get_db)):
    if payload.api_key_id and not payload.tenant_id:
        raise HTTPException(status_code=422, detail="api_key_id scope requires tenant_id")

    existing = db.query(RateLimitPolicy).filter(
        RateLimitPolicy.tenant_id.is_(None) if payload.tenant_id is None else RateLimitPolicy.tenant_id == payload.tenant_id,
        RateLimitPolicy.api_key_id.is_(None) if payload.api_key_id is None else RateLimitPolicy.api_key_id == payload.api_key_id,
    ).first()
    if existing:
        raise HTTPException(status_code=409, detail="Rate limit policy already exists for this scope")

    row = RateLimitPolicy(**payload.model_dump())
    db.add(row)
    db.commit()
    db.refresh(row)
    return row


@router.get("", response_model=list[RateLimitPolicyResponse])
def list_rate_limit_policies(db: Session = Depends(get_db)):
    return db.query(RateLimitPolicy).order_by(RateLimitPolicy.created_at.desc()).all()


@router.get("/{policy_id}", response_model=RateLimitPolicyResponse)
def get_rate_limit_policy(policy_id: UUID, db: Session = Depends(get_db)):
    row = db.query(RateLimitPolicy).filter(RateLimitPolicy.id == policy_id).first()
    if not row:
        raise HTTPException(status_code=404, detail="Rate limit policy not found")
    return row


@router.patch("/{policy_id}", response_model=RateLimitPolicyResponse)
def update_rate_limit_policy(policy_id: UUID, payload: RateLimitPolicyUpdate, db: Session = Depends(get_db)):
    row = db.query(RateLimitPolicy).filter(RateLimitPolicy.id == policy_id).first()
    if not row:
        raise HTTPException(status_code=404, detail="Rate limit policy not found")

    data = payload.model_dump(exclude_unset=True)
    for k, v in data.items():
        setattr(row, k, v)
    db.commit()
    db.refresh(row)
    return row


@router.delete("/{policy_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_rate_limit_policy(policy_id: UUID, db: Session = Depends(get_db)):
    row = db.query(RateLimitPolicy).filter(RateLimitPolicy.id == policy_id).first()
    if not row:
        raise HTTPException(status_code=404, detail="Rate limit policy not found")
    db.delete(row)
    db.commit()
    return None
