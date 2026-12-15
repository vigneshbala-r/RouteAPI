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
from app.providers.exceptions import (
    ProviderAvailabilityError,
    ProviderOutcomeUnknown,
)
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


def test_open_circuit_skips_provider_and_fails_over(monkeypatch):
    candidates = _make_candidates()
    monkeypatch.setattr(gateway_module, "select_providers", lambda *a, **k: candidates)

    # First candidate circuit is open (None), second is claimable.
    claim_calls = []

    def fake_claim(provider_id):
        claim_calls.append(str(provider_id))
        return None if len(claim_calls) == 1 else 42

    monkeypatch.setattr(gateway_module, "claim_provider", fake_claim)

    success_result = {
        "choices": [{"message": {"role": "assistant", "content": "ok"}}],
        "usage": {"prompt_tokens": 10, "completion_tokens": 5, "total_tokens": 15},
    }

    first_provider = SimpleNamespace(last_request_id="should-not-be-used", generate=AsyncMock())
    second_provider = SimpleNamespace(last_request_id="req_second", generate=AsyncMock(return_value=success_result))
    seq = iter([first_provider, second_provider])
    monkeypatch.setattr(gateway_module, "create_provider", lambda record: next(seq))

    recorded_success = []
    monkeypatch.setattr(gateway_module, "record_provider_success", lambda pid, gen: recorded_success.append((str(pid), gen)) or True)
    monkeypatch.setattr(gateway_module, "record_provider_failure", lambda *a, **k: (_ for _ in ()).throw(AssertionError("should not fail")))

    idempotency_key = f"cb-skip-{uuid.uuid4()}"
    response, tenant_id = _run_chat(monkeypatch, idempotency_key)

    assert response.status_code == 200, response.text
    assert first_provider.generate.await_count == 0
    assert second_provider.generate.await_count == 1
    assert recorded_success == [(str(candidates[1][1].id), 42)]

    with SessionLocal() as db:
        request = db.query(GatewayRequest).filter(
            GatewayRequest.tenant_id == tenant_id,
            GatewayRequest.idempotency_key == idempotency_key,
        ).one()
        attempts = db.query(ProviderAttempt).filter(ProviderAttempt.request_id == request.id).all()
        assert request.status == "success"
        # Only the claimed provider should create an attempt.
        assert len(attempts) == 1
        assert attempts[0].status == "success"


def test_availability_failure_records_circuit_failure(monkeypatch):
    candidates = _make_candidates()[:1]
    monkeypatch.setattr(gateway_module, "select_providers", lambda *a, **k: candidates)
    monkeypatch.setattr(gateway_module, "claim_provider", lambda pid: 7)

    failures = []
    monkeypatch.setattr(gateway_module, "record_provider_failure", lambda pid, gen: failures.append((str(pid), gen)) or True)
    monkeypatch.setattr(gateway_module, "record_provider_success", lambda *a, **k: (_ for _ in ()).throw(AssertionError("should not succeed")))

    provider = SimpleNamespace(
        last_request_id="req_avail_fail",
        generate=AsyncMock(side_effect=ProviderAvailabilityError("upstream 503")),
    )
    monkeypatch.setattr(gateway_module, "create_provider", lambda record: provider)

    idempotency_key = f"cb-avail-fail-{uuid.uuid4()}"
    response, tenant_id = _run_chat(monkeypatch, idempotency_key)

    assert response.status_code == 503, response.text
    assert failures == [(str(candidates[0][1].id), 7)]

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
        assert len(attempts) == 1
        assert attempts[0].status == "failed"
        assert reservation.status == "released"


def test_unknown_outcome_records_circuit_failure_and_keeps_reservation(monkeypatch):
    candidates = _make_candidates()[:1]
    monkeypatch.setattr(gateway_module, "select_providers", lambda *a, **k: candidates)
    monkeypatch.setattr(gateway_module, "claim_provider", lambda pid: 9)

    failures = []
    monkeypatch.setattr(
        gateway_module,
        "record_provider_failure",
        lambda pid, gen: failures.append((str(pid), gen)) or True,
    )
    monkeypatch.setattr(
        gateway_module,
        "record_provider_success",
        lambda *a, **k: (_ for _ in ()).throw(AssertionError("should not succeed")),
    )

    provider = SimpleNamespace(
        last_request_id="req_unknown",
        generate=AsyncMock(side_effect=ProviderOutcomeUnknown("timeout")),
    )
    monkeypatch.setattr(gateway_module, "create_provider", lambda record: provider)

    idempotency_key = f"cb-unknown-{uuid.uuid4()}"
    response, tenant_id = _run_chat(monkeypatch, idempotency_key)

    assert response.status_code == 504, response.text
    assert failures == [(str(candidates[0][1].id), 9)]

    with SessionLocal() as db:
        request = (
            db.query(GatewayRequest)
            .filter(
                GatewayRequest.tenant_id == tenant_id,
                GatewayRequest.idempotency_key == idempotency_key,
            )
            .one()
        )
        attempts = (
            db.query(ProviderAttempt)
            .filter(ProviderAttempt.request_id == request.id)
            .all()
        )
        reservation = (
            db.query(WalletTransaction)
            .filter(
                WalletTransaction.reference_id
                == f"{request.id}:reservation"
            )
            .one()
        )

        assert request.status == "unknown"
        assert len(attempts) == 1
        assert attempts[0].status == "unknown"
        assert reservation.status == "pending"

        # Cleanup: release the intentionally pending reservation so this
        # integration test doesn't leak reserved balance into other tests.
        from app.services.billing import release_wallet
        from app.models.billing import Wallet

        wallet = (
            db.query(Wallet)
            .filter(Wallet.tenant_id == tenant_id)
            .with_for_update()
            .one()
        )
        release_wallet(wallet, reservation, reservation.amount)
        request.status = "failed"
        db.commit()
