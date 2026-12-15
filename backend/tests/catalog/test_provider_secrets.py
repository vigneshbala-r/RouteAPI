import asyncio
import os
from types import SimpleNamespace

import httpx
import pytest

from app.core.config import settings
from app.providers.factory import create_provider
from app.services import provider_connectivity
from app.services.provider_connectivity import check_provider_connectivity
from app.services.provider_secrets import (
    ProviderSecretError,
    decrypt_secret,
    encrypt_secret,
    mask_secret,
    sanitize_error,
    secret_hint,
    validate_base_url,
    validate_env_var_name,
)


def test_encryption_roundtrip_and_masking():
    secret = "sk-live-abcdefghijklmnop"
    token = encrypt_secret(secret)

    assert token != secret
    assert decrypt_secret(token) == secret
    assert secret not in token
    assert secret_hint(secret) == "••••mnop"
    assert mask_secret(secret) == "••••mnop"
    assert mask_secret(None) == "<unset>"


def test_missing_or_invalid_encryption_key_is_rejected(monkeypatch):
    monkeypatch.setattr(settings, "PROVIDER_SECRET_ENCRYPTION_KEY", "")
    with pytest.raises(ProviderSecretError, match="not configured"):
        encrypt_secret("sk-live-test")

    monkeypatch.setattr(settings, "PROVIDER_SECRET_ENCRYPTION_KEY", "not-a-fernet-key")
    with pytest.raises(ProviderSecretError, match="not a valid Fernet key"):
        encrypt_secret("sk-live-test")


def test_sanitize_error_removes_secrets_and_url_credentials():
    secret = "sk-live-supersecret"
    message = (
        f"request failed with {secret} at https://user:password@example.invalid/v1"
    )

    clean = sanitize_error(message, [secret])

    assert secret not in clean
    assert "••••cret" in clean
    assert "user:password" not in clean


def test_config_validators_reject_unsafe_values():
    assert validate_env_var_name("MY_PROVIDER_API_KEY") == "MY_PROVIDER_API_KEY"
    with pytest.raises(ProviderSecretError):
        validate_env_var_name("my-provider-key")

    assert validate_base_url("https://example.invalid/v1/") == "https://example.invalid/v1"
    with pytest.raises(ProviderSecretError):
        validate_base_url("ftp://example.invalid")
    with pytest.raises(ProviderSecretError):
        validate_base_url("https://user:pass@example.invalid")


def test_factory_uses_encrypted_secret(monkeypatch):
    monkeypatch.delenv("SECRET_PROVIDER_API_KEY", raising=False)
    secret = "sk-encrypted-provider-key"
    provider_record = SimpleNamespace(
        name="Secret Provider",
        provider_type="openai_compatible",
        base_url="https://secret.example.invalid/v1",
        api_key_encrypted=encrypt_secret(secret),
        api_key_env_var=None,
    )

    provider = create_provider(provider_record)

    assert provider.api_key == secret
    assert provider.base_url == "https://secret.example.invalid/v1"


def test_factory_uses_env_var_secret(monkeypatch):
    monkeypatch.setenv("CUSTOM_PROVIDER_API_KEY", "sk-from-env-var")
    provider_record = SimpleNamespace(
        name="Custom Provider",
        provider_type="openai_compatible",
        base_url="https://custom.example.invalid/v1",
        api_key_encrypted=None,
        api_key_env_var="CUSTOM_PROVIDER_API_KEY",
    )

    provider = create_provider(provider_record)

    assert provider.api_key == "sk-from-env-var"


def test_connectivity_check_masks_secret_in_errors(monkeypatch):
    secret = "sk-connectivity-secret"
    provider_record = SimpleNamespace(
        name="Connectivity Provider",
        provider_type="openai_compatible",
        base_url="https://connectivity.example.invalid/v1",
        api_key_encrypted=encrypt_secret(secret),
        api_key_env_var=None,
    )

    class FakeClient:
        async def __aenter__(self):
            return self

        async def __aexit__(self, *args):
            return None

        async def get(self, url, headers):
            assert url.endswith("/models")
            assert headers["Authorization"] == f"Bearer {secret}"
            raise RuntimeError(f"boom with {secret}")

    monkeypatch.setattr(
        provider_connectivity.httpx,
        "AsyncClient",
        lambda **kwargs: FakeClient(),
    )

    result = asyncio.run(check_provider_connectivity(provider_record))

    assert result.ok is False
    assert result.error is not None
    assert secret not in result.error
    assert "••••cret" in result.error
