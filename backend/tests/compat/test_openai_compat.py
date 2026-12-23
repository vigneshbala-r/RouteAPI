import uuid
from types import SimpleNamespace
from unittest.mock import AsyncMock

from fastapi.testclient import TestClient
from sqlalchemy.orm import joinedload

from app.main import app
from app.core.database import SessionLocal
from app.auth.api_keys import get_current_tenant, hash_api_key
from app.api.openai_compat import get_current_tenant_compat
from app.models.identity import ApiKey, Tenant
from app.models.catalog import Provider
import app.api.gateway as gateway_module


API_KEY_ID = uuid.UUID("383a16ba-35e9-420a-99d4-51a1ce0c1512")


def _seeded_api_key():
    with SessionLocal() as db:
        return (
            db.query(ApiKey)
            .options(joinedload(ApiKey.tenant))
            .filter(ApiKey.id == API_KEY_ID)
            .one()
        )


def _make_candidate():
    with SessionLocal() as db:
        provider = db.query(Provider).filter(Provider.is_active.is_(True)).first()
        if provider is None:
            raise RuntimeError("No active provider exists for testing")
        return [(
            SimpleNamespace(provider_id=provider.id, provider_model_name="test-model-1"),
            SimpleNamespace(id=provider.id, name="Test Provider 1"),
        )]


def _success_result():
    return {
        "id": "chatcmpl-test-123",
        "choices": [{"index": 0, "message": {"role": "assistant", "content": "ok"}}],
        "usage": {"prompt_tokens": 10, "completion_tokens": 5, "total_tokens": 15},
    }


def test_v1_requires_api_key():
    with TestClient(app) as client:
        response = client.get("/v1/models")
    assert response.status_code == 401
    assert "API key" in response.json()["detail"]


def test_v1_models_accepts_x_api_key_header():
    api_key = _seeded_api_key()
    app.dependency_overrides[get_current_tenant_compat] = lambda: api_key
    try:
        with TestClient(app) as client:
            response = client.get("/v1/models", headers={"X-API-Key": "rt_live_test"})
    finally:
        app.dependency_overrides.pop(get_current_tenant_compat, None)

    assert response.status_code == 200, response.text
    body = response.json()
    assert body["object"] == "list"
    assert isinstance(body["data"], list)
    assert body["data"], "Expected at least one active model"
    entry = body["data"][0]
    assert entry["object"] == "model"
    assert "pricing" in entry


def test_v1_models_accepts_bearer_token():
    suffix = uuid.uuid4().hex
    raw_key = f"rt_live_{suffix}"

    with SessionLocal() as db:
        tenant = Tenant(
            name=f"Compat Tenant {suffix}",
            slug=f"compat-tenant-{suffix}",
        )
        db.add(tenant)
        db.flush()
        api_key = ApiKey(
            tenant_id=tenant.id,
            name="Compat test key",
            key_hash=hash_api_key(raw_key),
        )
        db.add(api_key)
        db.commit()
        tenant_id = tenant.id
        api_key_id = api_key.id

    try:
        with TestClient(app) as client:
            response = client.get(
                "/v1/models",
                headers={"Authorization": f"Bearer {raw_key}"},
            )
            bad = client.get(
                "/v1/models",
                headers={"Authorization": "Bearer rt_live_wrong"},
            )
        assert response.status_code == 200, response.text
        assert bad.status_code == 401
    finally:
        with SessionLocal() as db:
            db.query(ApiKey).filter(ApiKey.id == api_key_id).delete(
                synchronize_session=False
            )
            db.query(Tenant).filter(Tenant.id == tenant_id).delete(
                synchronize_session=False
            )
            db.commit()


def test_v1_chat_completions_returns_openai_shape(monkeypatch):
    candidates = _make_candidate()
    monkeypatch.setattr(gateway_module, "select_providers", lambda *a, **k: candidates)
    provider = SimpleNamespace(
        last_request_id="req_compat_ok",
        generate=AsyncMock(return_value=_success_result()),
    )
    monkeypatch.setattr(gateway_module, "create_provider", lambda record: provider)
    monkeypatch.setattr(gateway_module, "claim_provider", lambda pid: 1)
    monkeypatch.setattr(gateway_module, "record_provider_success", lambda *a, **k: True)
    monkeypatch.setattr(gateway_module, "record_provider_failure", lambda *a, **k: True)

    api_key = _seeded_api_key()
    app.dependency_overrides[get_current_tenant_compat] = lambda: api_key
    try:
        with TestClient(app) as client:
            response = client.post(
                "/v1/chat/completions",
                headers={
                    "X-API-Key": "rt_live_test",
                    "Idempotency-Key": f"compat-{uuid.uuid4()}",
                },
                json={
                    "model": "tb-gpt-6-astra",
                    "messages": [{"role": "user", "content": "compat test"}],
                    "max_tokens": 50,
                },
            )
    finally:
        app.dependency_overrides.pop(get_current_tenant_compat, None)

    assert response.status_code == 200, response.text
    body = response.json()
    assert body["object"] == "chat.completion"
    assert body["id"] == "chatcmpl-test-123"
    assert body["choices"][0]["message"]["content"] == "ok"
    assert body["usage"]["total_tokens"] == 15
    assert body["routeapi"]["cost_inr"] is not None
    assert "X-RateLimit-Limit" in response.headers
