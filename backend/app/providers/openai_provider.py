
import asyncio

import json
from typing import Any, AsyncIterator

import httpx

from app.providers.base import BaseProvider
from app.core.config import settings
from app.providers.exceptions import (
    ProviderAvailabilityError,
    ProviderOutcomeUnknown,
    ProviderRetryableError,
)


class OpenAIProvider(BaseProvider):

    RETRYABLE_STATUS_CODES = {
        429,
        502,
        503,
        504,
    }

    def __init__(
        self,
        api_key: str | None = None,
        base_url: str | None = None,
    ):
        self.api_key = (
            api_key if api_key is not None
            else settings.TOPBILLING_API_KEY
        )
        self.base_url = (
            base_url if base_url is not None
            else settings.TOPBILLING_BASE_URL
        )
        self.last_request_id: str | None = None

    async def generate(
        self,
        model: str,
        messages: list[dict],
        idempotency_key: str | None = None,
        **kwargs,
    ) -> dict:

        self.last_request_id = None

        if not self.api_key:
            raise ValueError("Top Billing API key is not configured")

        headers = {
            "Authorization": f"Bearer {self.api_key}",
            "Content-Type": "application/json",
        }

        if idempotency_key:
            headers["Idempotency-Key"] = idempotency_key

        payload = {
            "model": model,
            "messages": messages,
            **kwargs,
        }

        max_attempts = settings.PROVIDER_MAX_RETRIES + 1

        async with httpx.AsyncClient(
            timeout=settings.PROVIDER_TIMEOUT
        ) as client:

            for attempt in range(max_attempts):
                try:
                    response = await client.post(
                        f"{self.base_url}/chat/completions",
                        headers=headers,
                        json=payload,
                    )

                    # Capture the request ID before handling the status.
                    self.last_request_id = response.headers.get(
                        "x-request-id"
                    )

                    if response.status_code in self.RETRYABLE_STATUS_CODES:
                        if attempt == max_attempts - 1:
                            if response.status_code == 429:
                                raise ProviderRetryableError(
                                    "Provider rate limit persisted after internal retries."
                                )

                            raise ProviderAvailabilityError(
                                f"Provider returned HTTP {response.status_code} "
                                "after internal retries."
                            )

                        retry_after = response.headers.get("retry-after")

                        try:
                            delay = float(retry_after)
                            if delay < 0:
                                raise ValueError("Negative Retry-After")
                        except (TypeError, ValueError):
                            delay = (
                                settings.PROVIDER_RETRY_BASE_DELAY
                                * (2 ** attempt)
                            )

                        await asyncio.sleep(delay)
                        continue

                    response.raise_for_status()

                    return response.json()

                except httpx.HTTPStatusError:
                    raise

                except (
                    httpx.TimeoutException,
                    httpx.NetworkError,
                ) as exc:
                    raise ProviderOutcomeUnknown(
                        "Provider outcome is unknown because the "
                        "request timed out or a network error occurred."
                    ) from exc

        raise RuntimeError("Provider request failed unexpectedly")

    async def stream_generate(
        self,
        model: str,
        messages: list[dict],
        idempotency_key: str | None = None,
        **kwargs,
    ) -> AsyncIterator[dict[str, Any]]:

        self.last_request_id = None

        if not self.api_key:
            raise ValueError("Top Billing API key is not configured")

        headers = {
            "Authorization": f"Bearer {self.api_key}",
            "Content-Type": "application/json",
        }

        if idempotency_key:
            headers["Idempotency-Key"] = idempotency_key

        payload = {
            "model": model,
            "messages": messages,
            **kwargs,
        }

        max_attempts = settings.PROVIDER_MAX_RETRIES + 1

        async with httpx.AsyncClient(
            timeout=settings.PROVIDER_TIMEOUT
        ) as client:

            for attempt in range(max_attempts):
                try:
                    response = await client.post(
                        f"{self.base_url}/chat/completions",
                        headers=headers,
                        json=payload,
                    )

                    # Capture the request ID before handling the status.
                    self.last_request_id = response.headers.get(
                        "x-request-id"
                    )

                    if response.status_code in self.RETRYABLE_STATUS_CODES:
                        if attempt == max_attempts - 1:
                            if response.status_code == 429:
                                raise ProviderRetryableError(
                                    "Provider rate limit persisted after internal retries."
                                )

                            raise ProviderAvailabilityError(
                                f"Provider returned HTTP {response.status_code} "
                                "after internal retries."
                            )

                        retry_after = response.headers.get("retry-after")

                        try:
                            delay = float(retry_after)
                            if delay < 0:
                                raise ValueError("Negative Retry-After")
                        except (TypeError, ValueError):
                            delay = (
                                settings.PROVIDER_RETRY_BASE_DELAY
                                * (2 ** attempt)
                            )

                        await asyncio.sleep(delay)
                        continue

                    response.raise_for_status()

                    full_response = None
                    async for chunk in response.aiter_text():
                        if not chunk.strip():
                            continue
                        try:
                            data = json.loads(chunk)
                        except json.JSONDecodeError:
                            continue
                        if data.get("choices") and len(data["choices"]) > 0:
                            delta = data["choices"][0].get("delta", {})
                            if delta.get("content"):
                                yield {
                                    "choices": [
                                        {
                                            "index": 0,
                                            "delta": {"content": delta["content"]},
                                            "finish_reason": None,
                                        }
                                    ]
                                }
                            if data.get("usage"):
                                full_response = data
                        if data.get("id"):
                            self.last_request_id = data["id"]
                        if data.get("model"):
                            model = data["model"]

                    if full_response:
                        yield {
                            "choices": [
                                {
                                    "index": 0,
                                    "delta": {},
                                    "finish_reason": "stop",
                                }
                            ],
                            "usage": full_response["usage"],
                            "id": self.last_request_id or "",
                            "model": model,
                        }
                        return

                except httpx.HTTPStatusError:
                    raise

                except (
                    httpx.TimeoutException,
                    httpx.NetworkError,
                ) as exc:
                    raise ProviderOutcomeUnknown(
                        "Provider outcome is unknown because the "
                        "request timed out or a network error occurred."
                    ) from exc

        raise RuntimeError("Provider request failed unexpectedly")

