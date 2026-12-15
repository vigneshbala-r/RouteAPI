from __future__ import annotations

import os
import re
from urllib.parse import urlparse

from cryptography.fernet import Fernet, InvalidToken

from app.core.config import settings

_ENV_VAR_PATTERN = re.compile(r"^[A-Z][A-Z0-9_]*$")


class ProviderSecretError(ValueError):
    pass


def get_fernet() -> Fernet:
    key = settings.PROVIDER_SECRET_ENCRYPTION_KEY.strip()
    if not key:
        raise ProviderSecretError(
            "PROVIDER_SECRET_ENCRYPTION_KEY is not configured"
        )
    try:
        return Fernet(key.encode("utf-8"))
    except (ValueError, TypeError) as exc:
        raise ProviderSecretError(
            "PROVIDER_SECRET_ENCRYPTION_KEY is not a valid Fernet key"
        ) from exc


def encrypt_secret(secret: str) -> str:
    if not secret or not secret.strip():
        raise ProviderSecretError("Provider API key cannot be empty")
    if len(secret) > 4096:
        raise ProviderSecretError("Provider API key is too long")
    return get_fernet().encrypt(secret.encode("utf-8")).decode("utf-8")


def decrypt_secret(token: str) -> str:
    try:
        return get_fernet().decrypt(token.encode("utf-8")).decode("utf-8")
    except (InvalidToken, ValueError, TypeError) as exc:
        raise ProviderSecretError("Stored provider secret could not be decrypted") from exc


def secret_hint(secret: str) -> str:
    clean = secret.strip()
    if len(clean) <= 4:
        return "••••"
    return f"••••{clean[-4:]}"


def mask_secret(secret: str | None) -> str:
    if not secret:
        return "<unset>"
    return secret_hint(secret)


def sanitize_error(message: str, secrets: list[str | None]) -> str:
    clean = message
    for secret in secrets:
        if secret and len(secret) >= 4:
            clean = clean.replace(secret, mask_secret(secret))
    # Never include userinfo from a URL in operator-facing errors.
    clean = re.sub(r"://[^/@\s]+:[^/@\s]+@", "://***:***@", clean)
    return clean[:500]


def validate_env_var_name(name: str) -> str:
    clean = name.strip()
    if not _ENV_VAR_PATTERN.match(clean):
        raise ProviderSecretError(
            "api_key_env_var must be an uppercase environment variable name"
        )
    return clean


def validate_base_url(url: str | None, *, required: bool = True) -> str | None:
    if url is None or not url.strip():
        if required:
            raise ProviderSecretError("base_url is required")
        return None

    clean = url.strip().rstrip("/")
    parsed = urlparse(clean)
    if parsed.scheme not in {"http", "https"} or not parsed.netloc:
        raise ProviderSecretError("base_url must be an http(s) URL")
    if parsed.username or parsed.password or parsed.query or parsed.fragment:
        raise ProviderSecretError(
            "base_url must not contain credentials, query string, or fragment"
        )
    return clean


def env_secret(api_key_env_var: str | None) -> str | None:
    if not api_key_env_var:
        return None
    value = os.getenv(api_key_env_var)
    return value or None


def legacy_env_var_name(provider_name: str) -> str:
    normalized = (
        provider_name.strip().lower().replace("-", "_").replace(" ", "_")
    )
    return f"{normalized.upper()}_API_KEY"


def resolve_provider_credentials(provider_record) -> tuple[str, str]:
    """Resolve a provider API key and base URL without exposing secrets."""
    name = provider_record.name
    provider_name = name.lower().replace(" ", "_")

    api_key_env_var = getattr(provider_record, "api_key_env_var", None)
    api_key_encrypted = getattr(provider_record, "api_key_encrypted", None)

    if api_key_env_var:
        api_key = env_secret(api_key_env_var)
        if not api_key:
            raise ValueError(
                f"API key environment variable is not set: {api_key_env_var}"
            )
    elif api_key_encrypted:
        api_key = decrypt_secret(api_key_encrypted)
    else:
        api_key = os.getenv(legacy_env_var_name(name))

    base_url = validate_base_url(
        getattr(provider_record, "base_url", None), required=False
    )

    if provider_name == "top_billing":
        api_key = api_key or settings.TOPBILLING_API_KEY
        base_url = base_url or validate_base_url(
            settings.TOPBILLING_BASE_URL, required=False
        )

    if not api_key:
        raise ValueError(f"API key is not configured for provider: {name}")
    if not base_url:
        raise ValueError(f"Base URL is not configured for provider: {name}")

    return api_key, base_url
