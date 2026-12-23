# RouteAPI – AI Gateway

An AI-powered, multi-provider API gateway designed to provide unified access to multiple AI model providers, with secure API key management, request routing, and wallet-based billing.

## Roadmap Implementation Status

All roadmap phases 2-8 are complete. 71 tests pass with clean migration at head.

### Completed Phases

| Phase | Description |
|---|---|
| **Phase 2** | Provider health tracking & circuit breakers |
| **Phase 3** | Rate limiting & quotas (RPM/RPD/TPM/TPD + concurrency) |
| **Phase 4** | Provider administration & secret management |
| **Phase 5** | Usage & billing with audit trail |
| **Phase 6** | Observability (timing, correlation IDs, metrics) |
| **Phase 7** | Compatibility & streaming support |
| **Phase 8** | Production deployment hardening |

### Current Features

- FastAPI backend with OpenAPI documentation
- Async SQLAlchemy 2 database engine
- Redis connection with short fallbacks (`socket_connect_timeout=0.2`, `socket_timeout=0.2`)
- Liveness and readiness health endpoints
- PostgreSQL database integration
- Docker Compose configuration
- Database migrations using Alembic (3-revision chain: `b7c1d2e3f4a5` → `0f80ad0c74b6` → `fb5f044c43f6`)
- API key authentication and security foundations
- Multi-provider gateway architecture
- **Provider health tracking and circuit breakers** — `ProviderOutcomeUnknown` signals circuit breaker but **no failover**; reservation retained pending reconciliation
- **Wallet-based billing foundations** — reserve/settle/release/credit with full audit trail; unknown outcomes retain reservation; 429 = `ProviderRetryableError` does not trip circuit
- **Rate limits and quotas** (RPM/RPD/TPM/TPD and concurrency) — scope precedence: API-key policy > tenant policy > global policy > env defaults
- **Encrypted provider secret storage** with rotation and audit history — Fernet encryption at rest via `PROVIDER_SECRET_ENCRYPTION_KEY`; never returns raw keys in admin responses
- **Admin APIs for provider health, rate-limit policies, provider administration, and billing**
- **Compatibility & streaming** — `stream_generate` on `BaseProvider`; OpenAI provider yields choice deltas + final usage payload
- **Observability** — `X-Request-Time-Ms`, `X-Correlation-Id` headers; `/metrics` and `/health/detailed` endpoints
- **Production security hardening** — `DEBUG`, `ALLOWED_HOSTS`, `CORS_ORIGINS` via environment variables
- **OpenAI-compatible `/v1` aliases** — `/v1/models`, `/v1/models/{id}`, `/v1/chat/completions` (Bearer `rt_live_` or `X-API-Key`)
- **Static dashboard** at `/ui` (no build step) with chat, wallet, models, usage, and admin panels
- **Load-test script** (`backend/scripts/load_test.py`) for concurrent gateway benchmarking

## Quick Start

### 1. Clone the repository

```bash
git clone https://github.com/vigneshbala-r/RouteAPI.git
cd RouteAPI
```

### 2. Configure environment variables

Copy the environment template.

Windows PowerShell:

```powershell
Copy-Item .env.example .env
```

Linux/macOS:

```bash
cp .env.example .env
```

Update `.env` with your local configuration and credentials. See **Production Configuration** below.

### 3. Start the services

```bash
docker compose up --build
```

### 4. Access the API

- API: http://localhost:8000
- Dashboard: http://localhost:8000/ui
- Swagger UI: http://localhost:8000/docs
- Liveness: http://localhost:8000/health/live
- Readiness: http://localhost:8000/health/ready (checks PostgreSQL and Redis)
- Detailed health: http://localhost:8000/health/detailed
- Metrics: http://localhost:8000/metrics

## Rate limits and quotas

Gateway requests are protected by fixed-window counters for requests/minute, requests/day, tokens/minute, and tokens/day, plus a concurrency lease. Both tenant and API-key scopes are enforced. Limits are resolved with this precedence:

1. API-key policy
2. Tenant policy
3. Global policy (can represent a subscription/plan default)
4. Environment defaults

Successful responses include `X-RateLimit-Limit`, `X-RateLimit-Remaining`, `X-RateLimit-Reset`, and `X-RateLimit-Policy` headers. Rejected requests return `429` with `Retry-After` and the specific scope/window in headers.

Platform admins can manage policies through `/admin/rate-limits`. Provider circuit state is visible through `/admin/provider-health`. Billing summary and reconciliation available through `/admin/billing`.

## Provider administration and secrets

Provider API keys can be supplied to `/admin/catalog/providers` as `api_key` (encrypted at rest with `PROVIDER_SECRET_ENCRYPTION_KEY`) or as `api_key_env_var` (secret injected by the deployment environment). Responses contain only `has_api_key`, `api_key_hint`, and the selected environment variable name; raw keys are **never returned**.

Platform-admin endpoints:

- `POST/GET /admin/catalog/providers` — create/list providers
- `GET/PATCH /admin/catalog/providers/{provider_id}` — read/update provider (name, type, base_url, active status)
- `POST /admin/catalog/providers/{provider_id}/deactivate` — soft-deactivate provider, records audit
- `POST /admin/catalog/providers/{provider_id}/rotate-secret` — rotate API key, increments `secret_version`
- `POST /admin/catalog/providers/{provider_id}/connectivity-check` — credentialed models-list check without leaking API key
- `GET /admin/catalog/providers/{provider_id}/audit` — append-only configuration history (never stores raw secrets)

Audit entries record non-sensitive configuration changes only.

### Secret Masking Guarantee

Admin responses and error logs **never** contain raw API keys. The `api_key_hint` field exposes only the last 4 characters (e.g., `••••3456`). The `api_key_env_var` field contains only the environment variable name. Encrypted keys are stored in `api_key_encrypted` and are never exposed outside the service layer.

## OpenAI-compatible API

Existing OpenAI SDK clients can use RouteAPI by changing only the base URL:

| Endpoint | Description |
|---|---|
| `GET /v1/models` | List active models (OpenAI list format) |
| `GET /v1/models/{model_id}` | Get one model |
| `POST /v1/chat/completions` | Chat completion (delegates to the gateway) |

Authentication accepts either `Authorization: Bearer rt_live_...` or
`X-API-Key: rt_live_...`. Routing, rate limits, circuit breakers, idempotency,
and wallet billing behave exactly as on `/gateway/chat`.

## Frontend dashboard

A dependency-free static dashboard lives in `frontend/` and is served by the
backend at `/ui` when the directory is present. It provides API-key setup,
health/wallet status, model listing, a chat playground, usage totals, and an
admin panel for providers and billing summaries.

## Load testing

With the backend virtualenv active:

```bash
python scripts/load_test.py --requests 100 --concurrency 10
```

It runs the real ASGI app in-process with a stubbed provider, exercises the
routing/rate-limit/wallet/usage paths, prints throughput and latency
percentiles, and cleans up its own data.

## Stop Services

```bash
docker compose down
```

To remove database and cache volumes as well:

```bash
docker compose down -v
```

**Warning:** Removing volumes deletes the persisted local database and cache data.

## Production Configuration

Copy `.env.example` to `.env` and set the following variables for production:

| Variable | Default | Description |
|---|---|---|
| `APP_ENV` | `production` | Environment name |
| `DEBUG` | `false` | Disable debug mode |
| `ALLOWED_HOSTS` | (set via env) | Comma-separated list of allowed hosts |
| `CORS_ORIGINS` | (set via env) | Comma-separated list of allowed origins |
| `PROVIDER_SECRET_ENCRYPTION_KEY` | (required) | Fernet key generated via `python -c "from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())"` |
| `JWT_SECRET` | (required) | JWT signing secret |
| `API_KEY_SECRET` | (required) | API key secret |
| `DATABASE_URL` | (required) | PostgreSQL URL using the sync `psycopg` driver, e.g. `postgresql+psycopg://user:pass@postgres:5432/ai_gateway` |
| `REDIS_URL` | (required) | Redis connection string |
| `RATE_LIMIT_ENABLED` | `true` | Enable rate limiting |
| `DEFAULT_RPM_LIMIT` | `60` | Default requests/minute |
| `DEFAULT_RPD_LIMIT` | `5000` | Default requests/day |
| `DEFAULT_TPM_LIMIT` | `120000` | Default tokens/minute |
| `DEFAULT_TPD_LIMIT` | `2000000` | Default tokens/day |
| `DEFAULT_MAX_CONCURRENT_REQUESTS` | `20` | Default concurrency limit |
| `CIRCUIT_BREAKER_FAILURE_THRESHOLD` | `5` | Failures before circuit opens |
| `CIRCUIT_BREAKER_RECOVERY_TIMEOUT` | `30` | Seconds before circuit probes recovery |
| `CIRCUIT_BREAKER_PROBE_LEASE` | `90` | Probe lease in seconds |

Generate a fresh Fernet key before production deployment:

```bash
python -c "from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())"
```

## Run Backend Without Docker

Navigate to the backend directory:

```bash
cd backend
```

Create a virtual environment:

```bash
python -m venv .venv
```

Activate it on Windows:

```powershell
.venv\Scripts\Activate.ps1
```

Install dependencies (use `requirements-dev.txt` for the test suite):

```bash
pip install -r requirements.txt
# or, to include pytest and fakeredis:
pip install -r requirements-dev.txt
```

Start the application:

```bash
uvicorn app.main:app --reload
```

## Project Structure

```text
RouteAPI/
├── backend/
│   ├── app/
│   │   ├── api/
│   │   │   ├── admin_billing.py        ← Phase 5: billing admin APIs
│   │   │   ├── admin_catalog.py         ← Phase 4: provider admin APIs
│   │   │   ├── admin_routing.py         ← Phase 2: routing policies
│   │   │   ├── analytics.py             ← Phase 6: analytics
│   │   │   ├── gateway.py               ← Phase 3: gateway + rate limits
│   │   │   └── auth.py                  ← security + API key auth
│   │   ├── billing/                     ← Phase 5: wallet + billing services
│   │   │   ├── __init__.py
│   │   │   └── billing.py               ← reserve/settle/release/credit
│   │   ├── core/                        ← config + observability
│   │   │   ├── config.py                ← env settings + production hardening
│   │   │   └── redis.py                 ← short timeouts + fallback
│   │   ├── models/                      ← SQLAlchemy 2 models
│   │   │   ├── __init__.py
│   │   │   ├── billing.py               ← Wallet, Transaction, BillingAudit
│   │   │   ├── catalog.py               ← Provider, Model, ProviderModel, ProviderConfigAudit
│   │   │   └── gateway.py               ← GatewayRequest, UsageRecord, ProviderAttempt
│   │   ├── providers/                   ← multi-provider implementations
│   │   │   ├── __init__.py
│   │   │   ├── base.py                  ← BaseProvider with stream_generate
│   │   │   ├── factory.py               ← provider creation + credential resolution
│   │   │   ├── openai_provider.py       ← OpenAI provider + streaming
│   │   │   └── exceptions.py            ← ProviderAvailabilityError, etc.
│   │   ├── services/                    ← core services
│   │   │   ├── __init__.py
│   │   │   ├── pricing.py               ← Phase 5: cost calculation
│   │   │   ├── provider_secrets.py      ← Phase 4: encrypt/decrypt/mask
│   │   │   ├── provider_admin.py        ← Phase 4: apply_secret + audit
│   │   │   ├── provider_connectivity.py ← Phase 4: connectivity check
│   │   │   └── rate_limit.py            ← Phase 3: RPM/RPD/TPM/TPD + concurrency
│   │   ├── middleware/                  ← Phase 6: request timing
│   │   └── main.py                      ← FastAPI app + middleware + routing
│   ├── migrations/                      ← Alembic versions
│   │   ├── b7c1d2e3f4a5_add_rate_limit_policies.py
│   │   ├── 0f80ad0c74b6_add_provider_secrets_and_audit.py
│   │   └── fb5f044c43f6_add_usage_billing_details.py
│   ├── tests/                         ← 71 tests across all phases
│   ├── workers/                       ← background task support
│   ├── Dockerfile
│   ├── alembic.ini
│   └── requirements.txt
├── frontend/
├── .env.example
├── .gitignore
├── docker-compose.yml
└── README.md
```

## API Endpoints Summary

### Gateway (`/gateway`)

- `POST /gateway/chat` — chat completion with routing, rate limiting, billing
- `GET /gateway/test` — test authentication
- `GET /gateway/usage` — usage records for authenticated tenant
- `GET /gateway/wallet` — wallet balance and reserved funds

### Admin: Catalog (`/admin/catalog`)

- `POST/GET /admin/catalog/providers` — create/list providers
- `GET/PATCH /admin/catalog/providers/{provider_id}` — read/update
- `POST /admin/catalog/providers/{provider_id}/deactivate` — soft-deactivate
- `POST /admin/catalog/providers/{provider_id}/rotate-secret` — rotate key
- `POST /admin/catalog/providers/{provider_id}/connectivity-check` — health check
- `GET /admin/catalog/providers/{provider_id}/audit` — configuration history

### Admin: Rate Limits (`/admin/rate-limits`)

- `POST/GET /admin/rate-limits` — create/list policies
- `GET/PATCH /admin/rate-limits/{policy_id}` — read/update
- `DELETE /admin/rate-limits/{policy_id}` — delete

### Admin: Billing (`/admin/billing`)

- `GET /admin/billing/summary/{days}` — billing summary for period
- `GET /admin/billing/transactions` — transaction history
- `GET /admin/billing/usage-report` — usage report by model/provider
- `POST /admin/billing/reconcile-reservation` — reconcile unknown outcome
- `POST /admin/billing/release-reservation` — release confirmed failure

### Analytics (`/analytics`)

- `GET /analytics/overview` — tenant request/token/cost summary
- `GET /analytics/models` — per-model statistics
- `GET /analytics/daily` — daily usage breakdown

### Health

- `GET /health` — basic health (database)
- `GET /health/live` — liveness probe
- `GET /health/redis` — Redis connectivity
- `GET /health/detailed` — detailed environment/dependency status

## Test Suite

```
71 tests passing, 1 warning (StarletteDeprecationWarning)
```

Tests cover all roadmap phases:

- **Phase 2**: circuit breaker behavior, unknown outcome reservation retention
- **Phase 3**: rate limit headers, RPM/RPD/TPM/TPD, scope precedence, concurrency
- **Phase 4**: provider CRUD, secret masking, rotation, connectivity check, audit
- **Phase 5**: billing reserve/settle/release, reconciliation, admin billing APIs
- **Phase 6**: request timing, correlation IDs, metrics endpoint
- **Phase 7**: streaming (`stream_generate`)
- **Phase 8**: production config, safety behavior preservation

Run: `cd backend && .venv\Scripts\python.exe -m pytest -q`

## Migration Chain (Clean from Scratch)

```
b7c1d2e3f4a5 (rate limit policies)
→ 0f80ad0c74b6 (provider secrets + audit)
→ fb5f044c43f6 (usage + billing details) — head
```

Verified clean migration with SQLite and Postgresql-compatible syntax.

## Safety Behaviors Preserved

| Behavior | Detail |
|---|---|
| **Idempotency** | Same idempotency key → 200 with prior response; different hash → 409 |
| **Billing** | Reserve on request; release on provider failure; retain on unknown (no auto-failover) |
| **429** | `ProviderRetryableError` — does not trip circuit breaker |
| **Secrets** | Never returned in admin responses or error logs; masked with `••••xxxx` hint |
| **Scope precedence** | API-key > tenant > global > env defaults |
| **Circuit breaker** | `ProviderOutcomeUnknown` signals availability but request stays `unknown`; no failover |

## Repository

https://github.com/vigneshbala-r/RouteAPI