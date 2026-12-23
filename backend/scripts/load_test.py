"""Concurrent load test for POST /gateway/chat.

Runs the real FastAPI app in-process over ASGI with a stubbed provider, so the
routing, rate-limit, wallet reservation, settlement and usage code paths all
execute while latency comes from the app itself rather than a network hop.

Usage (from the backend directory):
    python scripts/load_test.py --requests 200 --concurrency 10
"""

from __future__ import annotations

import argparse
import asyncio
import statistics
import sys
import time
import uuid
from pathlib import Path
from types import SimpleNamespace

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import httpx

from app.api.gateway import router as gateway_router  # noqa: F401
import app.api.gateway as gateway_module
from app.auth.api_keys import get_current_tenant
from app.core.config import settings
from app.core.database import SessionLocal
from app.main import app
from app.models.billing import Wallet
from app.models.catalog import Provider
from app.models.gateway import GatewayRequest, ProviderAttempt, UsageRecord
from app.models.identity import ApiKey, Tenant
from app.models.billing import WalletTransaction
from decimal import Decimal


SUCCESS_RESULT = {
    "choices": [{"message": {"role": "assistant", "content": "load-test"}}],
    "usage": {"prompt_tokens": 10, "completion_tokens": 5, "total_tokens": 15},
}


async def fake_generate(*args, **kwargs):
    await asyncio.sleep(0.001)
    return SUCCESS_RESULT


def prepare(requests: int) -> SimpleNamespace:
    suffix = uuid.uuid4().hex
    with SessionLocal() as db:
        tenant = Tenant(name=f"Load Test {suffix}", slug=f"load-test-{suffix}")
        db.add(tenant)
        db.flush()
        api_key = ApiKey(
            tenant_id=tenant.id,
            name="load-test-key",
            key_hash=f"load-test-hash-{suffix}",
        )
        db.add(api_key)
        wallet = Wallet(
            tenant_id=tenant.id,
            currency="INR",
            balance=Decimal("100000.00000000"),
            reserved_balance=Decimal("0"),
        )
        db.add(wallet)
        provider = db.query(Provider).filter(Provider.is_active.is_(True)).first()
        if provider is None:
            raise RuntimeError("No active provider exists for testing")
        db.commit()
        db.refresh(api_key)
        return SimpleNamespace(
            tenant_id=tenant.id,
            api_key=api_key,
            wallet_id=wallet.id,
            provider_id=provider.id,
        )


def cleanup(context: SimpleNamespace) -> None:
    with SessionLocal() as db:
        request_ids = [
            r.id
            for r in db.query(GatewayRequest)
            .filter(GatewayRequest.tenant_id == context.tenant_id)
            .all()
        ]
        if request_ids:
            db.query(UsageRecord).filter(
                UsageRecord.request_id.in_(request_ids)
            ).delete(synchronize_session=False)
            db.query(ProviderAttempt).filter(
                ProviderAttempt.request_id.in_(request_ids)
            ).delete(synchronize_session=False)
            db.query(GatewayRequest).filter(
                GatewayRequest.id.in_(request_ids)
            ).delete(synchronize_session=False)
        db.query(WalletTransaction).filter(
            WalletTransaction.wallet_id == context.wallet_id
        ).delete(synchronize_session=False)
        db.query(Wallet).filter(Wallet.id == context.wallet_id).delete(
            synchronize_session=False
        )
        db.query(ApiKey).filter(
            ApiKey.tenant_id == context.tenant_id
        ).delete(synchronize_session=False)
        db.query(Tenant).filter(Tenant.id == context.tenant_id).delete(
            synchronize_session=False
        )
        db.commit()


def percentiles(latencies: list[float], points: dict[str, float]) -> dict[str, float]:
    ordered = sorted(latencies)
    out = {}
    for name, q in points.items():
        index = min(len(ordered) - 1, max(0, int(round(q * (len(ordered) - 1)))))
        out[name] = ordered[index]
    return out


async def run_load(total: int, concurrency: int) -> int:
    context = prepare(total)

    original = {
        "select_providers": gateway_module.select_providers,
        "create_provider": gateway_module.create_provider,
        "claim_provider": gateway_module.claim_provider,
        "record_provider_success": gateway_module.record_provider_success,
        "record_provider_failure": gateway_module.record_provider_failure,
    }
    candidate = [(
        SimpleNamespace(
            provider_id=context.provider_id,
            provider_model_name="load-test-model",
        ),
        SimpleNamespace(id=context.provider_id, name="Load Test Provider"),
    )]
    fake_provider = SimpleNamespace(
        last_request_id="req_load_test",
        generate=fake_generate,
    )
    gateway_module.select_providers = lambda *a, **k: candidate
    gateway_module.create_provider = lambda record: fake_provider
    gateway_module.claim_provider = lambda pid: 1
    gateway_module.record_provider_success = lambda *a, **k: True
    gateway_module.record_provider_failure = lambda *a, **k: True

    app.dependency_overrides[get_current_tenant] = lambda: context.api_key

    limit_backup = {
        "DEFAULT_RPM_LIMIT": settings.DEFAULT_RPM_LIMIT,
        "DEFAULT_RPD_LIMIT": settings.DEFAULT_RPD_LIMIT,
        "DEFAULT_TPM_LIMIT": settings.DEFAULT_TPM_LIMIT,
        "DEFAULT_TPD_LIMIT": settings.DEFAULT_TPD_LIMIT,
        "DEFAULT_MAX_CONCURRENT_REQUESTS": settings.DEFAULT_MAX_CONCURRENT_REQUESTS,
    }
    settings.DEFAULT_RPM_LIMIT = 1_000_000
    settings.DEFAULT_RPD_LIMIT = 1_000_000
    settings.DEFAULT_TPM_LIMIT = 1_000_000_000
    settings.DEFAULT_TPD_LIMIT = 1_000_000_000
    settings.DEFAULT_MAX_CONCURRENT_REQUESTS = concurrency + 10

    semaphore = asyncio.Semaphore(concurrency)
    latencies: list[float] = []
    statuses: dict[int, int] = {}

    transport = httpx.ASGITransport(app=app)
    started = time.perf_counter()

    try:
        async with httpx.AsyncClient(
            transport=transport,
            base_url="http://loadtest",
            timeout=60,
        ) as client:

            async def one_call() -> None:
                async with semaphore:
                    t0 = time.perf_counter()
                    response = await client.post(
                        "/gateway/chat",
                        headers={
                            "Idempotency-Key": f"load-{uuid.uuid4()}",
                        },
                        json={
                            "model": "tb-gpt-6-astra",
                            "messages": [
                                {"role": "user", "content": "load test"}
                            ],
                            "max_tokens": 50,
                        },
                    )
                    latencies.append((time.perf_counter() - t0) * 1000)
                    statuses[response.status_code] = (
                        statuses.get(response.status_code, 0) + 1
                    )

            await asyncio.gather(*(one_call() for _ in range(total)))
    finally:
        elapsed = time.perf_counter() - started
        app.dependency_overrides.pop(get_current_tenant, None)
        gateway_module.select_providers = original["select_providers"]
        gateway_module.create_provider = original["create_provider"]
        gateway_module.claim_provider = original["claim_provider"]
        gateway_module.record_provider_success = original["record_provider_success"]
        gateway_module.record_provider_failure = original["record_provider_failure"]
        for name, value in limit_backup.items():
            setattr(settings, name, value)
        cleanup(context)

    stats = percentiles(latencies, {"p50": 0.50, "p95": 0.95, "p99": 0.99})
    print(f"requests:      {total}")
    print(f"concurrency:   {concurrency}")
    print(f"statuses:      {statuses}")
    print(f"wall time:     {elapsed:.2f}s")
    print(f"throughput:    {total / elapsed:.1f} req/s")
    print(f"latency mean:  {statistics.mean(latencies):.1f} ms")
    for name, value in stats.items():
        print(f"latency {name}:    {value:.1f} ms")
    return 0 if statuses.get(200, 0) == total else 1


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--requests", type=int, default=100)
    parser.add_argument("--concurrency", type=int, default=10)
    args = parser.parse_args()
    return asyncio.run(run_load(args.requests, args.concurrency))


if __name__ == "__main__":
    raise SystemExit(main())
