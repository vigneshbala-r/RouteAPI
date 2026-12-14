
from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy.orm import Session
from app.auth.security import get_current_user
from app.core.database import get_db
from app.models.identity import User
from app.models.identity import Tenant, TenantUser
from app.auth.schemas import TenantResponse
from app.auth.schemas import ApiKeyCreate, ApiKeyResponse
from app.auth.api_keys import generate_api_key, hash_api_key
from app.models.identity import ApiKey
from app.models.billing import Wallet
from app.auth.schemas import UserRegister, UserLogin, TokenResponse, UserResponse
from app.auth.security import (
    hash_password,
    verify_password,
    create_access_token,
)

router = APIRouter(prefix="/auth", tags=["Authentication"])



@router.post("/register", response_model=UserResponse, status_code=201)
def register(payload: UserRegister, db: Session = Depends(get_db)):
    existing_user = db.query(User).filter(
        User.email == payload.email
    ).first()

    if existing_user:
        raise HTTPException(
            status_code=409,
            detail="Email already registered",
        )

    try:
        user = User(
            email=payload.email,
            password_hash=hash_password(payload.password),
        )

        db.add(user)
        db.flush()

        tenant = Tenant(
            name=f"{payload.email.split('@')[0]}'s Workspace",
            slug=f"workspace-{user.id.hex}",
        )

        db.add(tenant)
        db.flush()

        membership = TenantUser(
            user_id=user.id,
            tenant_id=tenant.id,
            role="owner",
        )

        db.add(membership)

        wallet = Wallet(
            tenant_id=tenant.id,
            currency="INR",
            balance=0,
            reserved_balance=0,
        )

        db.add(wallet)

        db.commit()
        db.refresh(user)

        return user

    except Exception:
        db.rollback()
        raise


@router.post("/login", response_model=TokenResponse)
def login(data: UserLogin, db: Session = Depends(get_db)):
    user = db.query(User).filter(
        User.email == data.email
    ).first()

    if not user or not verify_password(
        data.password, user.password_hash
    ):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid email or password",
        )

    if not user.is_active:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Account is inactive",
        )

    token = create_access_token(str(user.id))

    return TokenResponse(access_token=token)


@router.get("/me", response_model=UserResponse)
def get_me(current_user: User = Depends(get_current_user)):
    return UserResponse(
        id=str(current_user.id),
        email=current_user.email,
        is_active=current_user.is_active,
    )

@router.get("/tenants", response_model=list[TenantResponse])
def get_my_tenants(
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    memberships = (
        db.query(TenantUser)
        .filter(TenantUser.user_id == current_user.id)
        .all()
    )

    return [
        TenantResponse(
            id=membership.tenant.id,
            name=membership.tenant.name,
            slug=membership.tenant.slug,
            role=membership.role,
            is_active=membership.tenant.is_active,
        )
        for membership in memberships
    ]
    
@router.post("/api-keys", response_model=ApiKeyResponse, status_code=201)
def create_api_key(
    payload: ApiKeyCreate,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    membership = (
        db.query(TenantUser)
        .filter(TenantUser.user_id == current_user.id)
        .first()
    )

    if not membership:
        raise HTTPException(
            status_code=403,
            detail="No tenant available",
        )

    raw_key = generate_api_key()

    api_key = ApiKey(
        tenant_id=membership.tenant_id,
        name=payload.name,
        key_hash=hash_api_key(raw_key),
    )

    db.add(api_key)
    db.commit()
    db.refresh(api_key)

    return ApiKeyResponse(
        id=api_key.id,
        name=api_key.name,
        api_key=raw_key,
    )

@router.delete("/api-keys/{api_key_id}")
def revoke_api_key(
    api_key_id: str,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    memberships = (
        db.query(TenantUser)
        .filter(TenantUser.user_id == current_user.id)
        .all()
    )

    tenant_ids = [membership.tenant_id for membership in memberships]

    api_key = (
        db.query(ApiKey)
        .filter(
            ApiKey.id == api_key_id,
            ApiKey.tenant_id.in_(tenant_ids),
        )
        .first()
    )

    if not api_key:
        raise HTTPException(
            status_code=404,
            detail="API key not found",
        )

    if not api_key.is_active:
        raise HTTPException(
            status_code=400,
            detail="API key already revoked",
        )

    api_key.is_active = False
    db.commit()

    return {
        "message": "API key revoked successfully",
        "api_key_id": str(api_key.id),
    }