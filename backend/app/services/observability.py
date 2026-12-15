from __future__ import annotations

import time
import uuid
from typing import Any

from fastapi import Request, Response
from starlette.middleware.base import BaseHTTPMiddleware


class RequestTimingMiddleware(BaseHTTPMiddleware):
    """Middleware that adds request timing headers and correlation IDs."""

    async def dispatch(self, request: Request, call_next):
        start_time = time.perf_counter()
        correlation_id = str(uuid.uuid4())

        response: Response = await call_next(request)

        elapsed_ms = (time.perf_counter() - start_time) * 1000
        response.headers["X-Request-Time-Ms"] = f"{elapsed_ms:.2f}"
        response.headers["X-Correlation-Id"] = correlation_id

        return response


def get_request_id() -> str | None:
    """Extract request ID from query/header if available."""
    return None


def log_request(
    method: str,
    path: str,
    status_code: int,
    duration_ms: float,
    correlation_id: str,
    tenant_id: str | None = None,
) -> None:
    """Structured request logging for observability."""
    import logging

    logger = logging.getLogger("routeapi.access")
    logger.info(
        "request",
        extra={
            "method": method,
            "path": path,
            "status_code": status_code,
            "duration_ms": round(duration_ms, 2),
            "correlation_id": correlation_id,
            "tenant_id": tenant_id,
        },
    )


def log_error(
    error: str,
    correlation_id: str,
    tenant_id: str | None = None,
    request_id: str | None = None,
) -> None:
    """Structured error logging for observability."""
    import logging

    logger = logging.getLogger("routeapi.error")
    logger.error(
        "error",
        extra={
            "error": error[:500],
            "correlation_id": correlation_id,
            "tenant_id": tenant_id,
            "request_id": request_id,
        },
    )
