import uuid
from types import SimpleNamespace
from unittest.mock import AsyncMock

from fastapi.testclient import TestClient
from sqlalchemy.orm import joinedload

from app.main import app
from app.core.database import SessionLocal
from app.auth.api_keys import get_current_tenant
from app.models.identity import ApiKey
from app.models.rate_limit import RateLimitPolicy
import app.api.gateway as gateway_module
from app.core.config import settings


API_KEY_ID = uuid.UUID("383a16ba-35e9-420a-99d4-51a1ce0c1512")


def _make_candidate():
    with SessionLocal() as db:
        from app.models.catalog import Provider

        provider = db.query(Provider).filter(Provider.is_active.is_(True)).first()
        if provider is None:
            raise RuntimeError("No active provider exists for testing")
        return [(
            SimpleNamespace(provider_id=provider.id, provider_model_name="test-model-1"),
            SimpleNamespace(id=provider.id, name="Test Provider 1"),
        )]


def _success_result():
    return {
        "choices": [{"message": {"role": "assistant", "content": "ok"}}],
        "usage": {"prompt_tokens": 10, "completion_tokens": 5, "total_tokens": 15},
    }


def _post_chat(client, idempotency_key):
    return client.post(
        "/gateway/chat",
        headers={"Idempotency-Key": idempotency_key},
        json={
            "model": "tb-gpt-6-astra",
            "messages": [{"role": "user", "content": "rate limit test"}],
            "max_tokens": 50,
        },
    )


def test_rate_limit_headers_present_on_success(monkeypatch):
    candidates = _make_candidate()
    monkeypatch.setattr(gateway_module, "select_providers", lambda *a, **k: candidates)
    provider = SimpleNamespace(last_request_id="req_rl_ok", generate=AsyncMock(return_value=_success_result()))
    monkeypatch.setattr(gateway_module, "create_provider", lambda record: provider)
    monkeypatch.setattr(gateway_module, "claim_provider", lambda pid: 1)
    monkeypatch.setattr(gateway_module, "record_provider_success", lambda *a, **k: True)
    monkeypatch.setattr(gateway_module, "record_provider_failure", lambda *a, **k: True)

    with SessionLocal() as db:
        api_key = (
            db.query(ApiKey)
            .options(joinedload(ApiKey.tenant))
            .filter(ApiKey.id == API_KEY_ID)
            .one()
        )
    app.dependency_overrides[get_current_tenant] = lambda: api_key
    try:
        with TestClient(app) as client:
            resp = _post_chat(client, f"rl-headers-{uuid.uuid4()}")
    finally:
        app.dependency_overrides.pop(get_current_tenant, None)

    assert resp.status_code == 200, resp.text
    assert "X-RateLimit-Limit" in resp.headers
    assert "X-RateLimit-Remaining" in resp.headers
    assert "X-RateLimit-Reset" in resp.headers
    assert resp.headers.get("X-RateLimit-Policy")


def test_requests_per_minute_limit_returns_429(monkeypatch):
    candidates = _make_candidate()
    monkeypatch.setattr(gateway_module, "select_providers", lambda *a, **k: candidates)
    provider = SimpleNamespace(last_request_id="req_rl_rpm", generate=AsyncMock(return_value=_success_result()))
    monkeypatch.setattr(gateway_module, "create_provider", lambda record: provider)
    monkeypatch.setattr(gateway_module, "claim_provider", lambda pid: 1)
    monkeypatch.setattr(gateway_module, "record_provider_success", lambda *a, **k: True)
    monkeypatch.setattr(gateway_module, "record_provider_failure", lambda *a, **k: True)

    monkeypatch.setattr(settings, "DEFAULT_RPM_LIMIT", 1)
    monkeypatch.setattr(settings, "DEFAULT_RPD_LIMIT", 1000)
    monkeypatch.setattr(settings, "DEFAULT_TPM_LIMIT", 100000)
    monkeypatch.setattr(settings, "DEFAULT_TPD_LIMIT", 1000000)
    monkeypatch.setattr(settings, "DEFAULT_MAX_CONCURRENT_REQUESTS", 10)

    with SessionLocal() as db:
        api_key = (
            db.query(ApiKey)
            .options(joinedload(ApiKey.tenant))
            .filter(ApiKey.id == API_KEY_ID)
            .one()
        )
    app.dependency_overrides[get_current_tenant] = lambda: api_key
    try:
        with TestClient(app) as client:
            first = _post_chat(client, f"rl-rpm-1-{uuid.uuid4()}")
            second = _post_chat(client, f"rl-rpm-2-{uuid.uuid4()}")
    finally:
        app.dependency_overrides.pop(get_current_tenant, None)

    assert first.status_code == 200, first.text
    assert second.status_code == 429, second.text
    assert second.headers.get("Retry-After") is not None
    assert second.headers.get("X-RateLimit-Window") in {"rpm", "rpd", "tpm", "tpd", "concurrency"}
    assert "exceeded" in second.json()["detail"].lower()


def test_api_key_policy_overrides_defaults(monkeypatch):
    candidates = _make_candidate()
    monkeypatch.setattr(gateway_module, "select_providers", lambda *a, **k: candidates)
    provider = SimpleNamespace(last_request_id="req_rl_pol", generate=AsyncMock(return_value=_success_result()))
    monkeypatch.setattr(gateway_module, "create_provider", lambda record: provider)
    monkeypatch.setattr(gateway_module, "claim_provider", lambda pid: 1)
    monkeypatch.setattr(gateway_module, "record_provider_success", lambda *a, **k: True)
    monkeypatch.setattr(gateway_module, "record_provider_failure", lambda *a, **k: True)

    # Defaults permissive, but API-key policy strict.
    monkeypatch.setattr(settings, "DEFAULT_RPM_LIMIT", 100)
    monkeypatch.setattr(settings, "DEFAULT_RPD_LIMIT", 1000)
    monkeypatch.setattr(settings, "DEFAULT_TPM_LIMIT", 100000)
    monkeypatch.setattr(settings, "DEFAULT_TPD_LIMIT", 1000000)
    monkeypatch.setattr(settings, "DEFAULT_MAX_CONCURRENT_REQUESTS", 10)

    with SessionLocal() as db:
        api_key = (
            db.query(ApiKey)
            .options(joinedload(ApiKey.tenant))
            .filter(ApiKey.id == API_KEY_ID)
            .one()
        )
        policy = RateLimitPolicy(
            name=f"test-api-key-policy-{uuid.uuid4().hex}",
            tenant_id=api_key.tenant_id,
            api_key_id=api_key.id,
            requests_per_minute=1,
            requests_per_day=100,
            tokens_per_minute=100000,
            tokens_per_day=1000000,
            max_concurrent_requests=10,
            is_active=True,
        )
        db.add(policy)
        db.commit()
        db.refresh(policy)
        policy_id = policy.id

        # Commit expires ORM instances; reload with tenant eagerly loaded.
        db.expunge_all()
        api_key = (
            db.query(ApiKey)
            .options(joinedload(ApiKey.tenant))
            .filter(ApiKey.id == API_KEY_ID)
            .one()
        )

    app.dependency_overrides[get_current_tenant] = lambda: api_key
    try:
        with TestClient(app) as client:
            first = _post_chat(client, f"rl-pol-1-{uuid.uuid4()}")
            second = _post_chat(client, f"rl-pol-2-{uuid.uuid4()}")
    finally:
        app.dependency_overrides.pop(get_current_tenant, None)
        with SessionLocal() as db:
            db.query(RateLimitPolicy).filter(RateLimitPolicy.id == policy_id).delete()
            db.commit()

    assert first.status_code == 200, first.text
    assert second.status_code == 429, second.text
