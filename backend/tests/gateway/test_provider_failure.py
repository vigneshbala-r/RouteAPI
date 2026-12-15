
import uuid

from fastapi.testclient import TestClient

from app.main import app
from app.core.database import SessionLocal
from app.auth.api_keys import get_current_tenant
from app.models.identity import ApiKey
from app.models.billing import Wallet, WalletTransaction
from app.models.gateway import GatewayRequest, ProviderAttempt
from app.providers.openai_provider import OpenAIProvider
from app.providers.exceptions import ProviderOutcomeUnknown

import app.api.gateway as gateway_module


API_KEY_ID = uuid.UUID(
    "383a16ba-35e9-420a-99d4-51a1ce0c1512"
)


async def simulated_provider_failure(self, **kwargs):
    raise RuntimeError("Simulated provider failure for testing")


def test_provider_failure_releases_wallet_reservation(monkeypatch):
    monkeypatch.setattr(
        OpenAIProvider,
        "generate",
        simulated_provider_failure,
    )

    with SessionLocal() as db:
        api_key = (
            db.query(ApiKey)
            .filter(ApiKey.id == API_KEY_ID)
            .one()
        )

        tenant_id = api_key.tenant_id

        wallet_before = (
            db.query(Wallet)
            .filter(Wallet.tenant_id == tenant_id)
            .one()
        )

        original_balance = wallet_before.balance
        original_reserved = wallet_before.reserved_balance

    app.dependency_overrides[get_current_tenant] = lambda: api_key

    idempotency_key = f"provider-failure-test-{uuid.uuid4()}"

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
                            "content": "Simulate provider failure",
                        }
                    ],
                    "max_tokens": 50,
                },
            )
    finally:
        app.dependency_overrides.pop(get_current_tenant, None)

    assert response.status_code == 502, response.text

    with SessionLocal() as db:
        gateway_request = (
            db.query(GatewayRequest)
            .filter(
                GatewayRequest.tenant_id == tenant_id,
                GatewayRequest.idempotency_key == idempotency_key,
            )
            .one()
        )

        wallet_after = (
            db.query(Wallet)
            .filter(Wallet.tenant_id == tenant_id)
            .one()
        )

        reservation = (
            db.query(WalletTransaction)
            .filter(
                WalletTransaction.reference_id
                == f"{gateway_request.id}:reservation"
            )
            .one()
        )

        provider_attempt = (
            db.query(ProviderAttempt)
            .filter(
                ProviderAttempt.request_id == gateway_request.id
            )
            .one()
        )

        assert gateway_request.status == "failed"
        assert reservation.status == "released"
        assert wallet_after.balance == original_balance
        assert wallet_after.reserved_balance == original_reserved

        assert provider_attempt.status == "failed"
        assert provider_attempt.error_message is not None


async def simulated_provider_success(self, **kwargs):
    self.last_request_id = "req_test_success_123"

    return {
        "choices": [
            {
                "message": {
                    "role": "assistant",
                    "content": "Simulated successful response",
                }
            }
        ],
        "usage": {
            "prompt_tokens": 10,
            "completion_tokens": 5,
            "total_tokens": 15,
        },
    }


def simulated_settlement_failure(*args, **kwargs):
    raise RuntimeError("Simulated billing settlement failure")


def test_settlement_failure_keeps_reservation_for_reconciliation(
    monkeypatch,
):
    monkeypatch.setattr(
        OpenAIProvider,
        "generate",
        simulated_provider_success,
    )

    monkeypatch.setattr(
        gateway_module,
        "settle_wallet",
        simulated_settlement_failure,
    )

    with SessionLocal() as db:
        api_key = (
            db.query(ApiKey)
            .filter(ApiKey.id == API_KEY_ID)
            .one()
        )

        tenant_id = api_key.tenant_id

        wallet_before = (
            db.query(Wallet)
            .filter(Wallet.tenant_id == tenant_id)
            .one()
        )

        original_balance = wallet_before.balance
        original_reserved = wallet_before.reserved_balance

    app.dependency_overrides[get_current_tenant] = lambda: api_key

    idempotency_key = f"settlement-failure-test-{uuid.uuid4()}"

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
                            "content": "Simulate settlement failure",
                        }
                    ],
                    "max_tokens": 50,
                },
            )
    finally:
        app.dependency_overrides.pop(get_current_tenant, None)

    assert response.status_code == 500, response.text
    assert "reconciliation" in response.json()["detail"].lower()

    with SessionLocal() as db:
        gateway_request = (
            db.query(GatewayRequest)
            .filter(
                GatewayRequest.tenant_id == tenant_id,
                GatewayRequest.idempotency_key == idempotency_key,
            )
            .one()
        )

        wallet = (
            db.query(Wallet)
            .filter(Wallet.tenant_id == tenant_id)
            .one()
        )

        reservation = (
            db.query(WalletTransaction)
            .filter(
                WalletTransaction.reference_id
                == f"{gateway_request.id}:reservation"
            )
            .one()
        )

        provider_attempt = (
            db.query(ProviderAttempt)
            .filter(
                ProviderAttempt.request_id == gateway_request.id
            )
            .one()
        )

        assert gateway_request.status != "success"
        assert reservation.status == "pending"
        assert wallet.balance == original_balance
        assert wallet.reserved_balance == (
            original_reserved + reservation.amount
        )

        assert provider_attempt.status == "success"
        assert (
            provider_attempt.provider_request_id
            == "req_test_success_123"
        )
        assert provider_attempt.latency_ms is not None

        # Clean up this test's deliberately pending reservation.
        from app.services.billing import release_wallet

        release_wallet(wallet, reservation, reservation.amount)
        gateway_request.status = "failed"
        db.commit()


async def simulated_unknown_provider_outcome(self, **kwargs):
    simulated_unknown_provider_outcome.calls += 1
    raise ProviderOutcomeUnknown("Simulated provider timeout")


simulated_unknown_provider_outcome.calls = 0


def test_unknown_provider_outcome_retains_reservation_and_blocks_retry(
    monkeypatch,
):
    simulated_unknown_provider_outcome.calls = 0

    monkeypatch.setattr(
        OpenAIProvider,
        "generate",
        simulated_unknown_provider_outcome,
    )

    with SessionLocal() as db:
        api_key = (
            db.query(ApiKey)
            .filter(ApiKey.id == API_KEY_ID)
            .one()
        )

        tenant_id = api_key.tenant_id

        wallet_before = (
            db.query(Wallet)
            .filter(Wallet.tenant_id == tenant_id)
            .one()
        )

        original_balance = wallet_before.balance
        original_reserved = wallet_before.reserved_balance

    app.dependency_overrides[get_current_tenant] = lambda: api_key

    idempotency_key = f"unknown-outcome-test-{uuid.uuid4()}"

    request_payload = {
        "model": "tb-gpt-6-astra",
        "messages": [
            {
                "role": "user",
                "content": "Simulate provider timeout",
            }
        ],
        "max_tokens": 50,
    }

    try:
        with TestClient(app) as client:
            response = client.post(
                "/gateway/chat",
                headers={"Idempotency-Key": idempotency_key},
                json=request_payload,
            )

            assert response.status_code == 504, response.text
            assert simulated_unknown_provider_outcome.calls == 1

            retry_response = client.post(
                "/gateway/chat",
                headers={"Idempotency-Key": idempotency_key},
                json=request_payload,
            )

            assert retry_response.status_code == 409
            assert simulated_unknown_provider_outcome.calls == 1

    finally:
        app.dependency_overrides.pop(get_current_tenant, None)

    with SessionLocal() as db:
        gateway_request = (
            db.query(GatewayRequest)
            .filter(
                GatewayRequest.tenant_id == tenant_id,
                GatewayRequest.idempotency_key == idempotency_key,
            )
            .one()
        )

        wallet = (
            db.query(Wallet)
            .filter(Wallet.tenant_id == tenant_id)
            .one()
        )

        reservation = (
            db.query(WalletTransaction)
            .filter(
                WalletTransaction.reference_id
                == f"{gateway_request.id}:reservation"
            )
            .one()
        )

        provider_attempt = (
            db.query(ProviderAttempt)
            .filter(
                ProviderAttempt.request_id == gateway_request.id
            )
            .one()
        )

        assert gateway_request.status == "unknown"
        assert reservation.status == "pending"
        assert wallet.balance == original_balance
        assert wallet.reserved_balance == (
            original_reserved + reservation.amount
        )

        assert provider_attempt.status == "unknown"
        assert provider_attempt.error_message is not None

        # Release the test reservation to restore the test wallet.
        from app.services.billing import release_wallet

        release_wallet(wallet, reservation, reservation.amount)
        gateway_request.status = "failed"
        db.commit()
