from __future__ import annotations

import time
from dataclasses import asdict, dataclass

import httpx

from app.core.config import settings
from app.services.provider_secrets import (
    ProviderSecretError,
    resolve_provider_credentials,
    sanitize_error,
)


@dataclass
class ConnectivityResult:
    ok: bool
    status_code: int | None = None
    latency_ms: int | None = None
    error: str | None = None

    def response_dict(self) -> dict:
        return asdict(self)

    def audit_dict(self) -> dict:
        return {
            "ok": self.ok,
            "status_code": self.status_code,
            "latency_ms": self.latency_ms,
            "error": self.error,
        }


async def check_provider_connectivity(provider_record) -> ConnectivityResult:
    """Perform a credentialed models-list check without leaking the API key."""
    try:
        api_key, base_url = resolve_provider_credentials(provider_record)
    except (ProviderSecretError, ValueError) as exc:
        return ConnectivityResult(ok=False, error=sanitize_error(str(exc), []))

    started = time.perf_counter()
    try:
        async with httpx.AsyncClient(
            timeout=settings.PROVIDER_CONNECTIVITY_TIMEOUT
        ) as client:
            response = await client.get(
                f"{base_url}/models",
                headers={"Authorization": f"Bearer {api_key}"},
            )
        latency_ms = int((time.perf_counter() - started) * 1000)
        ok = 200 <= response.status_code < 400
        error = None
        if not ok:
            error = f"Provider returned HTTP {response.status_code}"
        return ConnectivityResult(
            ok=ok,
            status_code=response.status_code,
            latency_ms=latency_ms,
            error=error,
        )
    except httpx.HTTPError as exc:
        return ConnectivityResult(
            ok=False,
            error=sanitize_error(
                f"{type(exc).__name__}: {exc}",
                [api_key],
            ),
        )
    except Exception as exc:
        return ConnectivityResult(
            ok=False,
            error=sanitize_error(
                f"Connectivity check failed: {type(exc).__name__}: {exc}",
                [api_key],
            ),
        )
