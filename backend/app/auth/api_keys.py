import hashlib
import hmac
import secrets


def generate_api_key() -> str:
    return "rt_live_" + secrets.token_urlsafe(32)


def hash_api_key(api_key: str) -> str:
    return hashlib.sha256(api_key.encode("utf-8")).hexdigest()


def verify_api_key(api_key: str, stored_hash: str) -> bool:
    generated_hash = hash_api_key(api_key)
    return hmac.compare_digest(generated_hash, stored_hash)

from fastapi import Depends, Header, HTTPException
from sqlalchemy.orm import Session

from app.core.database import get_db
from app.models.identity import ApiKey, Tenant


def resolve_api_key(x_api_key: str, db: Session) -> ApiKey:
    """Resolve and validate a raw RouteAPI key against the database."""
    if not x_api_key.startswith("rt_live_"):
        raise HTTPException(
            status_code=401,
            detail="Invalid API key",
        )

    key_hash = hash_api_key(x_api_key)

    api_key = (
        db.query(ApiKey)
        .filter(
            ApiKey.key_hash == key_hash,
            ApiKey.is_active == True,
        )
        .first()
    )

    if not api_key:
        raise HTTPException(
            status_code=401,
            detail="Invalid or revoked API key",
        )

    tenant = (
        db.query(Tenant)
        .filter(
            Tenant.id == api_key.tenant_id,
            Tenant.is_active == True,
        )
        .first()
    )

    if not tenant:
        raise HTTPException(
            status_code=403,
            detail="Tenant is inactive",
        )

    return api_key


def get_current_tenant(
    x_api_key: str = Header(..., alias="X-API-Key"),
    db: Session = Depends(get_db),
):
    return resolve_api_key(x_api_key, db)
