from __future__ import annotations

from datetime import datetime, timezone
from typing import Any
from uuid import UUID

from sqlalchemy.orm import Session

from app.models.catalog import Provider, ProviderConfigAudit
from app.services.provider_secrets import (
    encrypt_secret,
    secret_hint,
    validate_env_var_name,
)


def record_provider_audit(
    db: Session,
    *,
    provider_id: UUID,
    action: str,
    changed_by_user_id: UUID | None,
    details: dict[str, Any],
) -> ProviderConfigAudit:
    audit = ProviderConfigAudit(
        provider_id=provider_id,
        changed_by_user_id=changed_by_user_id,
        action=action,
        details=details,
    )
    db.add(audit)
    db.flush()
    return audit


def apply_provider_secret(
    provider: Provider,
    *,
    api_key: str | None = None,
    api_key_env_var: str | None = None,
    rotate: bool = False,
) -> dict[str, Any]:
    """Apply a secret source to a provider and return non-sensitive audit data."""
    if bool(api_key) == bool(api_key_env_var):
        raise ValueError("Provide exactly one of api_key or api_key_env_var")

    previous_hint = provider.api_key_hint
    previous_env_var = provider.api_key_env_var

    if api_key:
        provider.api_key_encrypted = encrypt_secret(api_key)
        provider.api_key_hint = secret_hint(api_key)
        provider.api_key_env_var = None
        source = "encrypted"
    else:
        provider.api_key_env_var = validate_env_var_name(api_key_env_var or "")
        provider.api_key_encrypted = None
        provider.api_key_hint = None
        source = "env_var"

    if rotate:
        provider.secret_version = (provider.secret_version or 1) + 1
    elif not provider.secret_version:
        provider.secret_version = 1

    provider.secret_rotated_at = datetime.now(timezone.utc)

    return {
        "secret_source": source,
        "hint": provider.api_key_hint,
        "previous_hint": previous_hint,
        "env_var": provider.api_key_env_var,
        "previous_env_var": previous_env_var,
        "secret_version": provider.secret_version,
    }
