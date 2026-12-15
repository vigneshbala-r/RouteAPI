
from types import SimpleNamespace

import pytest

from app.providers.factory import create_provider
from app.providers.openai_provider import OpenAIProvider


def test_top_billing_uses_settings_fallback(monkeypatch):
    monkeypatch.delenv("TOP_BILLING_API_KEY", raising=False)

    monkeypatch.setattr(
        "app.services.provider_secrets.settings.TOPBILLING_API_KEY",
        "test-top-billing-key",
    )
    monkeypatch.setattr(
        "app.services.provider_secrets.settings.TOPBILLING_BASE_URL",
        "https://topbilling.example/v1",
    )

    provider_record = SimpleNamespace(
        name="Top Billing",
        provider_type="openai_compatible",
        base_url=None,
    )

    provider = create_provider(provider_record)

    assert isinstance(provider, OpenAIProvider)
    assert provider.api_key == "test-top-billing-key"
    assert provider.base_url == "https://topbilling.example/v1"


def test_other_provider_uses_own_configuration(monkeypatch):
    monkeypatch.setenv("OPENAI_API_KEY", "test-openai-key")

    provider_record = SimpleNamespace(
        name="OpenAI",
        provider_type="openai_compatible",
        base_url="https://api.openai.com/v1",
    )

    provider = create_provider(provider_record)

    assert isinstance(provider, OpenAIProvider)
    assert provider.api_key == "test-openai-key"
    assert provider.base_url == "https://api.openai.com/v1"


def test_missing_api_key_raises_error(monkeypatch):
    monkeypatch.delenv("OPENAI_API_KEY", raising=False)

    provider_record = SimpleNamespace(
        name="OpenAI",
        provider_type="openai_compatible",
        base_url="https://api.openai.com/v1",
    )

    with pytest.raises(
        ValueError,
        match="API key is not configured",
    ):
        create_provider(provider_record)


def test_missing_base_url_raises_error(monkeypatch):
    monkeypatch.setenv("OPENAI_API_KEY", "test-openai-key")

    provider_record = SimpleNamespace(
        name="OpenAI",
        provider_type="openai_compatible",
        base_url=None,
    )

    with pytest.raises(
        ValueError,
        match="Base URL is not configured",
    ):
        create_provider(provider_record)


def test_unsupported_provider_type_raises_error():
    provider_record = SimpleNamespace(
        name="Unsupported Provider",
        provider_type="unsupported",
        base_url=None,
    )

    with pytest.raises(
        ValueError,
        match="Unsupported provider type",
    ):
        create_provider(provider_record)
