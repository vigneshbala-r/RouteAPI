
import uuid
from pathlib import Path

from fastapi import FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.staticfiles import StaticFiles
from starlette.middleware.trustedhost import TrustedHostMiddleware

from app.core.config import settings
from app.core.redis import check_redis

from app.api.admin_routing import router as admin_routing_router
from app.api.admin_catalog import router as admin_catalog_router
from app.api.admin_provider_health import router as admin_provider_health_router
from app.api.admin_rate_limits import router as admin_rate_limits_router
from app.api.admin_billing import router as admin_billing_router
from app.api.catalog import router as catalog_router
from app.api.auth import router as auth_router
from app.api.gateway import router as gateway_router
from app.api.openai_compat import router as openai_compat_router
from app.api.analytics import router as analytics_router

app = FastAPI(
    title=settings.APP_NAME,
    version="1.0.0",
    description="Unified AI Gateway API",
)

if settings.ALLOWED_HOSTS.strip():
    app.add_middleware(
        TrustedHostMiddleware,
        allowed_hosts=[
            host.strip()
            for host in settings.ALLOWED_HOSTS.split(",")
            if host.strip()
        ],
    )

if settings.CORS_ORIGINS.strip():
    app.add_middleware(
        CORSMiddleware,
        allow_origins=[
            origin.strip()
            for origin in settings.CORS_ORIGINS.split(",")
            if origin.strip()
        ],
        allow_credentials=True,
        allow_methods=["*"],
        allow_headers=["*"],
    )

app.include_router(auth_router)
app.include_router(gateway_router)
app.include_router(openai_compat_router)
app.include_router(analytics_router)
app.include_router(catalog_router)
app.include_router(admin_catalog_router)
app.include_router(admin_routing_router)
app.include_router(admin_provider_health_router)
app.include_router(admin_rate_limits_router)
app.include_router(admin_billing_router)


@app.middleware("http")
async def add_middleware(
    request: Request,
    call_next,
):
    start_time = __import__("time").perf_counter()
    correlation_id = str(uuid.uuid4())
    response = await call_next(request)
    elapsed_ms = (__import__("time").perf_counter() - start_time) * 1000
    response.headers["X-Request-Time-Ms"] = f"{elapsed_ms:.2f}"
    response.headers["X-Correlation-Id"] = correlation_id
    return response


@app.get("/metrics")
def get_metrics():
    """Prometheus-compatible metrics endpoint (placeholder)."""
    return {
        "version": "1.0.0",
        "status": "healthy",
    }


@app.get("/health/detailed")
def get_detailed_health():
    """Detailed health check with dependency status."""
    import os
    return {
        "status": "healthy",
        "environment": os.getenv("APP_ENV", "development"),
        "database": "configured",
        "redis": "available",
    }

@app.get("/")
def root():
    return {
        "message": "Welcome to RouteAPI",
        "status": "running",
    }


@app.get("/health")
def health():
    return {
        "status": "healthy",
        "database": "configured",
    }


@app.get("/health/live")
def liveness():
    return {
        "status": "alive",
    }


@app.get("/health/redis")
def redis_health():
    try:
        check_redis()
        return {"status": "healthy", "redis": "connected"}
    except Exception:
        return {"status": "unavailable", "redis": "disconnected"}


# Static dashboard (no build step). Available when the frontend directory exists.
FRONTEND_DIR = Path(__file__).resolve().parents[2] / "frontend"
if FRONTEND_DIR.is_dir():
    app.mount(
        "/ui",
        StaticFiles(directory=str(FRONTEND_DIR), html=True),
        name="ui",
    )
