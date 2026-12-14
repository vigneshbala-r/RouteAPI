
from fastapi import FastAPI
from app.api.auth import router as auth_router
from app.core.config import settings
from app.core.database import engine
from app.core.redis import check_redis
from app.api.gateway import router as gateway_router
app = FastAPI(
    title=settings.APP_NAME,
    version="1.0.0",
    description="Unified AI Gateway API",
)

app.include_router(auth_router)
app.include_router(gateway_router)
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


@app.get("/health/redis")
def redis_health():
    try:
        check_redis()
        return {"status": "healthy", "redis": "connected"}
    except Exception:
        return {"status": "unavailable", "redis": "disconnected"}
