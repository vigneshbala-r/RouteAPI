
import httpx
import pytest

import app.providers.openai_provider as provider_module
from app.providers.openai_provider import OpenAIProvider
from app.providers.exceptions import (
    ProviderAvailabilityError,
    ProviderRetryableError,
)

@pytest.mark.anyio
async def test_provider_retries_temporary_server_error(monkeypatch):
    request_count = 0
    idempotency_keys = []

    def handler(request):
        nonlocal request_count
        request_count += 1

        idempotency_keys.append(
            request.headers.get("Idempotency-Key")
        )

        if request_count == 1:
            return httpx.Response(
                503,
                headers={
                    "x-request-id": "req_test_failed_attempt",
                },
                json={"error": "Temporary unavailable"},
                request=request,
            )

        return httpx.Response(
            200,
            headers={
                "x-request-id": "req_test_success_after_retry",
            },
            json={"choices": [], "usage": {}},
            request=request,
        )

    transport = httpx.MockTransport(handler)
    real_async_client = httpx.AsyncClient

    monkeypatch.setattr(
        provider_module.httpx,
        "AsyncClient",
        lambda **kwargs: real_async_client(
            transport=transport,
            **kwargs,
        ),
    )

    monkeypatch.setattr(
        provider_module.settings,
        "PROVIDER_MAX_RETRIES",
        2,
    )
    monkeypatch.setattr(
        provider_module.settings,
        "PROVIDER_RETRY_BASE_DELAY",
        0,
    )

    provider = OpenAIProvider()
    provider.api_key = "test-key"
    provider.base_url = "https://test-provider.example/v1"

    result = await provider.generate(
        model="test-model",
        messages=[{"role": "user", "content": "Hello"}],
        idempotency_key="routeapi-test-request-123",
    )

    assert request_count == 2
    assert result["choices"] == []

    assert idempotency_keys == [
        "routeapi-test-request-123",
        "routeapi-test-request-123",
    ]

    assert (
        provider.last_request_id
        == "req_test_success_after_retry"
    )


@pytest.mark.anyio
async def test_provider_captures_request_id_from_failed_response(
    monkeypatch,
):
    def handler(request):
        return httpx.Response(
            400,
            headers={
                "x-request-id": "req_test_failed_400",
            },
            json={"error": "Invalid request"},
            request=request,
        )

    transport = httpx.MockTransport(handler)
    real_async_client = httpx.AsyncClient

    monkeypatch.setattr(
        provider_module.httpx,
        "AsyncClient",
        lambda **kwargs: real_async_client(
            transport=transport,
            **kwargs,
        ),
    )

    provider = OpenAIProvider()
    provider.api_key = "test-key"
    provider.base_url = "https://test-provider.example/v1"

    with pytest.raises(httpx.HTTPStatusError):
        await provider.generate(
            model="test-model",
            messages=[{"role": "user", "content": "Hello"}],
        )

    assert provider.last_request_id == "req_test_failed_400"


@pytest.mark.anyio
async def test_provider_does_not_retry_client_error(monkeypatch):
    request_count = 0

    def handler(request):
        nonlocal request_count
        request_count += 1

        return httpx.Response(
            400,
            json={"error": "Invalid request"},
            request=request,
        )

    transport = httpx.MockTransport(handler)
    real_async_client = httpx.AsyncClient

    monkeypatch.setattr(
        provider_module.httpx,
        "AsyncClient",
        lambda **kwargs: real_async_client(
            transport=transport,
            **kwargs,
        ),
    )

    monkeypatch.setattr(
        provider_module.settings,
        "PROVIDER_MAX_RETRIES",
        2,
    )

    provider = OpenAIProvider()
    provider.api_key = "test-key"
    provider.base_url = "https://test-provider.example/v1"

    with pytest.raises(httpx.HTTPStatusError):
        await provider.generate(
            model="test-model",
            messages=[{"role": "user", "content": "Hello"}],
        )

    assert request_count == 1


@pytest.mark.anyio
async def test_provider_does_not_retry_internal_server_error(monkeypatch):
    request_count = 0

    def handler(request):
        nonlocal request_count
        request_count += 1

        return httpx.Response(
            500,
            json={"error": "Internal server error"},
            request=request,
        )

    transport = httpx.MockTransport(handler)
    real_async_client = httpx.AsyncClient

    monkeypatch.setattr(
        provider_module.httpx,
        "AsyncClient",
        lambda **kwargs: real_async_client(
            transport=transport,
            **kwargs,
        ),
    )

    monkeypatch.setattr(
        provider_module.settings,
        "PROVIDER_MAX_RETRIES",
        2,
    )

    provider = OpenAIProvider()
    provider.api_key = "test-key"
    provider.base_url = "https://test-provider.example/v1"

    with pytest.raises(httpx.HTTPStatusError):
        await provider.generate(
            model="test-model",
            messages=[{"role": "user", "content": "Hello"}],
        )

    assert request_count == 1


@pytest.mark.anyio
async def test_provider_stops_after_maximum_retries(monkeypatch):
    request_count = 0

    def handler(request):
        nonlocal request_count
        request_count += 1

        return httpx.Response(
            503,
            json={"error": "Service unavailable"},
            request=request,
        )

    transport = httpx.MockTransport(handler)
    real_async_client = httpx.AsyncClient

    monkeypatch.setattr(
        provider_module.httpx,
        "AsyncClient",
        lambda **kwargs: real_async_client(
            transport=transport,
            **kwargs,
        ),
    )

    monkeypatch.setattr(
        provider_module.settings,
        "PROVIDER_MAX_RETRIES",
        2,
    )
    monkeypatch.setattr(
        provider_module.settings,
        "PROVIDER_RETRY_BASE_DELAY",
        0,
    )

    provider = OpenAIProvider()
    provider.api_key = "test-key"
    provider.base_url = "https://test-provider.example/v1"

    with pytest.raises(ProviderAvailabilityError):
        await provider.generate(
            model="test-model",
            messages=[{"role": "user", "content": "Hello"}],
        )

    assert request_count == 3

@pytest.mark.anyio
async def test_provider_raises_retryable_error_after_rate_limit_retries(
    monkeypatch,
):
    request_count = 0

    def handler(request):
        nonlocal request_count
        request_count += 1

        return httpx.Response(
            429,
            headers={
                "x-request-id": "req_test_rate_limited",
            },
            json={"error": "Rate limit exceeded"},
            request=request,
        )

    transport = httpx.MockTransport(handler)
    real_async_client = httpx.AsyncClient

    monkeypatch.setattr(
        provider_module.httpx,
        "AsyncClient",
        lambda **kwargs: real_async_client(
            transport=transport,
            **kwargs,
        ),
    )

    monkeypatch.setattr(
        provider_module.settings,
        "PROVIDER_MAX_RETRIES",
        2,
    )
    monkeypatch.setattr(
        provider_module.settings,
        "PROVIDER_RETRY_BASE_DELAY",
        0,
    )

    provider = OpenAIProvider()
    provider.api_key = "test-key"
    provider.base_url = "https://test-provider.example/v1"

    with pytest.raises(ProviderRetryableError):
        await provider.generate(
            model="test-model",
            messages=[{"role": "user", "content": "Hello"}],
        )

    assert request_count == 3
    assert provider.last_request_id == "req_test_rate_limited"