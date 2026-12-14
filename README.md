# AI Gateway

Initial scaffold for a multi-provider AI API gateway.

## Included in this milestone

- FastAPI application with OpenAPI docs
- Async SQLAlchemy 2 database engine
- Redis connection
- Liveness and readiness health endpoints
- Docker Compose for PostgreSQL, Redis, and the backend

## Prerequisites

- Docker Desktop (or Docker Engine + Compose)
- Git

## Quick start

1. Copy the environment template:

   ```bash
   cp .env.example .env
   ```

   On Windows PowerShell:

   ```powershell
   Copy-Item .env.example .env
   ```

2. Start the services:

   ```bash
   docker compose up --build
   ```

3. Open:

   - API: http://localhost:8000
   - Swagger UI: http://localhost:8000/docs
   - Liveness: http://localhost:8000/health/live
   - Readiness: http://localhost:8000/health/ready

The readiness endpoint checks PostgreSQL and Redis. It returns HTTP 503 if either dependency is unavailable.

## Run backend outside Docker

Create a virtual environment, install `backend/requirements.txt`, and set `DATABASE_URL` and `REDIS_URL` to local service addresses (normally `localhost`, not the Compose service names).

```bash
cd backend
python -m venv .venv
# Activate the virtual environment, then:
pip install -r requirements.txt
uvicorn app.main:app --reload
```

## Stop services

```bash
docker compose down
```

To also delete local database/cache volumes (destructive):

```bash
docker compose down -v
```

## Next milestone

Add the SQLAlchemy entity models and Alembic migrations based on the agreed ER diagram.
