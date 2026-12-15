import uuid
from types import SimpleNamespace
from unittest.mock import AsyncMock

from fastapi.testclient import TestClient

from app.main import app
from app.core.database import SessionLocal
from app.auth.api_keys import get_current_tenant
from app.models.identity import ApiKey
from app.models.gateway import GatewayRequest, ProviderAttempt
from app.models.billing import WalletTransaction
from app.providers.exceptions import ProviderRetryableError
import app.api.gateway as gateway_module


API_KEY_ID = uuid.UUID("383a16ba-35e9-420a-99d4-51a1ce0c1512")


def _make_candidates():
    with SessionLocal() as db:
        from app.models.catalog import Provider

        existing_provider = (
            db.query(Provider).filter(Provider.is_active.is_(True)).first()
        )
        if existing_provider is None:
            raise RuntimeError("No active provider exists for testing")
        provider_id = existing_provider.id

    return [
        (
            SimpleNamespace(provider_id=provider_id, provider_model_name="test-model-1"),
            SimpleNamespace(id=provider_id, name="Test Provider 1"),
        ),
        (
            SimpleNamespace(provider_id=provider_id, provider_model_name="test-model-2"),
            SimpleNamespace(id=provider_id, name="Test Provider 2"),
        ),
    ]


def _run_chat(monkeypatch, idempotency_key):
    with SessionLocal() as db:
        api_key = db.query(ApiKey).filter(ApiKey.id == API_KEY_ID).one()
        tenant_id = api_key.tenant_id

    app.dependency_overrides[get_current_tenant] = lambda: api_key
    try:
        with TestClient(app) as client:
            response = client.post(
                "/gateway/chat",
                headers={"Idempotency-Key": idempotency_key},
                json={
                    "model": "tb-gpt-6-astra",
                    "messages": [{"role": "user", "content": "Circuit breaker test"}],
                    "max_tokens": 50,
                },
            )
    finally:
        app.dependency_overrides.pop(get_current_tenant, None)
    return response, tenant_id


def test_all_circuits_open_returns_503_and_releases_reservation(monkeypatch):
    candidates = _make_candidates()
    monkeypatch.setattr(gateway_module, "select_providers", lambda *a, **k: candidates)
    monkeypatch.setattr(gateway_module, "claim_provider", lambda pid: None)

    provider = SimpleNamespace(last_request_id="x", generate=AsyncMock())
    monkeypatch.setattr(gateway_module, "create_provider", lambda record: provider)
    monkeypatch.setattr(gateway_module, "record_provider_failure", lambda *a, **k: (_ for _ in ()).throw(AssertionError("no failure should be recorded")))
    monkeypatch.setattr(gateway_module, "record_provider_success", lambda *a, **k: (_ for _ in ()).throw(AssertionError("no success should be recorded")))

    idempotency_key = f"cb-all-open-{uuid.uuid4()}"
    response, tenant_id = _run_chat(monkeypatch, idempotency_key)

    assert response.status_code == 503, response.text
    assert provider.generate.await_count == 0

    with SessionLocal() as db:
        request = db.query(GatewayRequest).filter(
            GatewayRequest.tenant_id == tenant_id,
            GatewayRequest.idempotency_key == idempotency_key,
        ).one()
        attempts = db.query(ProviderAttempt).filter(ProviderAttempt.request_id == request.id).all()
        reservation = db.query(WalletTransaction).filter(
            WalletTransaction.reference_id == f"{request.id}:reservation"
        ).one()
        assert request.status == "failed"
        assert attempts == []
        assert reservation.status == "released"


def test_rate_limit_does_not_record_circuit_failure(monkeypatch):
    candidates = _make_candidates()[:1]
    monkeypatch.setattr(gateway_module, "select_providers", lambda *a, **k: candidates)
    monkeypatch.setattr(gateway_module, "claim_provider", lambda pid: 11)

    monkeypatch.setattr(gateway_module, "record_provider_failure", lambda *a, **k: (_ for _ in ()).throw(AssertionError("rate limit should not count as circuit failure")))
    monkeypatch.setattr(gateway_module, "record_provider_success", lambda *a, **k: (_ for _ in ()).throw(AssertionError("no success")))

    provider = SimpleNamespace(
        last_request_id="req_429",
        generate=AsyncMock(side_effect=ProviderRetryableError("rate limited")),
    )
    monkeypatch.setattr(gateway_module, "create_provider", lambda record: provider)

    idempotency_key = f"cb-ratelimit-{uuid.uuid4()}"
    response, tenant_id = _run_chat(monkeypatch, idempotency_key)

    assert response.status_code == 502, response.text

    with SessionLocal() as db:
        request = db.query(GatewayRequest).filter(
            GatewayRequest.tenant_id == tenant_id,
            GatewayRequest.idempotency_key == idempotency_key,
        ).one()
        reservation = db.query(WalletTransaction).filter(
            WalletTransaction.reference_id == f"{request.id}:reservation"
        ).one()
        assert request.status == "failed"
        assert reservation.status == "released"
