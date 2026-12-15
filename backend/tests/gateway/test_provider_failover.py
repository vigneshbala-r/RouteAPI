
import uuid
from types import SimpleNamespace
from unittest.mock import AsyncMock

from fastapi.testclient import TestClient

from app.main import app
from app.core.database import SessionLocal
from app.auth.api_keys import get_current_tenant
from app.models.identity import ApiKey
from app.models.billing import Wallet, WalletTransaction
from app.models.gateway import GatewayRequest, ProviderAttempt
from app.models.catalog import Provider
from app.providers.exceptions import (
    ProviderOutcomeUnknown,
    ProviderRetryableError,
)
import app.api.gateway as gateway_module


API_KEY_ID = uuid.UUID(
    "383a16ba-35e9-420a-99d4-51a1ce0c1512"
)


def make_candidates():
    with SessionLocal() as db:
        existing_provider = (
            db.query(Provider)
            .filter(Provider.is_active.is_(True))
            .first()
        )

        if existing_provider is None:
            raise RuntimeError("No active provider exists for testing")

        provider_id = existing_provider.id

    candidates = []

    for index in range(2):
        mapping = SimpleNamespace(
            provider_id=provider_id,
            provider_model_name=f"test-model-{index + 1}",
        )

        provider_record = SimpleNamespace(
            id=provider_id,
            name=f"Test Provider {index + 1}",
        )

        candidates.append((mapping, provider_record))

    return candidates


def make_success_result():
    return {
        "choices": [
            {
                "message": {
                    "role": "assistant",
                    "content": "Failover successful",
                }
            }
        ],
        "usage": {
            "prompt_tokens": 10,
            "completion_tokens": 5,
            "total_tokens": 15,
        },
    }


def execute_gateway_request(monkeypatch, idempotency_key):
    with SessionLocal() as db:
        api_key = (
            db.query(ApiKey)
            .filter(ApiKey.id == API_KEY_ID)
            .one()
        )

        tenant_id = api_key.tenant_id

    # Each test supplies its own select_providers mock.
    # Do not overwrite that mock here.
    app.dependency_overrides[get_current_tenant] = lambda: api_key

    try:
        with TestClient(app) as client:
            response = client.post(
                "/gateway/chat",
                headers={
                    "Idempotency-Key": idempotency_key,
                },
                json={
                    "model": "tb-gpt-6-astra",
                    "messages": [
                        {
                            "role": "user",
                            "content": "Test automatic provider failover",
                        }
                    ],
                    "max_tokens": 50,
                },
            )
    finally:
        app.dependency_overrides.pop(get_current_tenant, None)

    return response, tenant_id


def test_rate_limit_on_first_provider_fails_over_to_second(
    monkeypatch,
):
    candidates = make_candidates()

    monkeypatch.setattr(
        gateway_module,
        "select_providers",
        lambda *args, **kwargs: candidates,
    )

    first_provider = SimpleNamespace(last_request_id="req_rate_limited")
    second_provider = SimpleNamespace(last_request_id="req_success")

    first_generate = AsyncMock(
        side_effect=ProviderRetryableError("Rate limited")
    )
    second_generate = AsyncMock(return_value=make_success_result())

    provider_sequence = iter([
        first_provider,
        second_provider,
    ])

    def create_provider(provider_record):
        provider = next(provider_sequence)

        if provider is first_provider:
            provider.generate = first_generate
        else:
            provider.generate = second_generate

        return provider

    monkeypatch.setattr(
        gateway_module,
        "create_provider",
        create_provider,
    )

    settle_calls = []
    original_settle = gateway_module.settle_wallet

    def tracked_settlement(*args, **kwargs):
        settle_calls.append(1)
        return original_settle(*args, **kwargs)

    monkeypatch.setattr(
        gateway_module,
        "settle_wallet",
        tracked_settlement,
    )

    idempotency_key = f"failover-success-{uuid.uuid4()}"

    response, tenant_id = execute_gateway_request(
        monkeypatch,
        idempotency_key,
    )

    assert response.status_code == 200, response.text
    assert first_generate.await_count == 1
    assert second_generate.await_count == 1
    assert len(settle_calls) == 1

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
            .order_by(ProviderAttempt.created_at.asc())
            .all()
        )

        reservations = (
            db.query(WalletTransaction)
            .filter(
                WalletTransaction.reference_id
                == f"{request.id}:reservation"
            )
            .all()
        )

        debits = (
            db.query(WalletTransaction)
            .filter(
                WalletTransaction.reference_id
                == f"{request.id}:debit"
            )
            .all()
        )

        assert request.status == "success"
        assert len(attempts) == 2
        assert attempts[0].status == "failed"
        assert attempts[1].status == "success"
        assert len(reservations) == 1
        assert reservations[0].status == "completed"
        assert len(debits) == 1


def test_unknown_outcome_stops_failover(monkeypatch):
    candidates = make_candidates()

    monkeypatch.setattr(
        gateway_module,
        "select_providers",
        lambda *args, **kwargs: candidates,
    )

    first_provider = SimpleNamespace(last_request_id=None)
    second_provider = SimpleNamespace(last_request_id=None)

    first_generate = AsyncMock(
        side_effect=ProviderOutcomeUnknown("Unknown outcome")
    )
    second_generate = AsyncMock(return_value=make_success_result())

    provider_sequence = iter([
        first_provider,
        second_provider,
    ])

    def create_provider(provider_record):
        provider = next(provider_sequence)

        provider.generate = (
            first_generate
            if provider is first_provider
            else second_generate
        )

        return provider

    monkeypatch.setattr(
        gateway_module,
        "create_provider",
        create_provider,
    )

    idempotency_key = f"failover-unknown-{uuid.uuid4()}"

    response, tenant_id = execute_gateway_request(
        monkeypatch,
        idempotency_key,
    )

    assert response.status_code == 504
    assert first_generate.await_count == 1
    assert second_generate.await_count == 0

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

        from app.services.billing import release_wallet

        wallet = (
            db.query(Wallet)
            .filter(Wallet.tenant_id == tenant_id)
            .with_for_update()
            .one()
        )

        release_wallet(wallet, reservation, reservation.amount)
        request.status = "failed"
        db.commit()


def test_all_rate_limited_providers_release_reservation(
    monkeypatch,
):
    candidates = make_candidates()

    monkeypatch.setattr(
        gateway_module,
        "select_providers",
        lambda *args, **kwargs: candidates,
    )

    generate_calls = []

    class RateLimitedProvider:
        last_request_id = "req_rate_limited"

        async def generate(self, **kwargs):
            generate_calls.append(1)
            raise ProviderRetryableError("Rate limited")

    monkeypatch.setattr(
        gateway_module,
        "create_provider",
        lambda provider_record: RateLimitedProvider(),
    )

    idempotency_key = f"failover-exhausted-{uuid.uuid4()}"

    response, tenant_id = execute_gateway_request(
        monkeypatch,
        idempotency_key,
    )

    assert response.status_code == 502
    assert len(generate_calls) == 2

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

        assert request.status == "failed"
        assert len(attempts) == 2
        assert all(a.status == "failed" for a in attempts)
        assert reservation.status == "released"


def test_generic_provider_error_does_not_fail_over(
    monkeypatch,
):
    candidates = make_candidates()

    monkeypatch.setattr(
        gateway_module,
        "select_providers",
        lambda *args, **kwargs: candidates,
    )

    generate_calls = []

    class FailingProvider:
        last_request_id = None

        async def generate(self, **kwargs):
            generate_calls.append(1)
            raise RuntimeError("Unexpected provider failure")

    monkeypatch.setattr(
        gateway_module,
        "create_provider",
        lambda provider_record: FailingProvider(),
    )

    idempotency_key = f"failover-generic-{uuid.uuid4()}"

    response, tenant_id = execute_gateway_request(
        monkeypatch,
        idempotency_key,
    )

    assert response.status_code == 502
    assert len(generate_calls) == 1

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

        assert request.status == "failed"
        assert len(attempts) == 1
        assert attempts[0].status == "failed"
        assert reservation.status == "released"
