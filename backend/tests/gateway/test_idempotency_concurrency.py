
import asyncio
import threading
import uuid
from concurrent.futures import ThreadPoolExecutor

from fastapi.testclient import TestClient

from app.main import app
from app.core.database import SessionLocal
from app.auth.api_keys import get_current_tenant
from app.models.identity import ApiKey
from app.models.billing import Wallet, WalletTransaction
from app.models.gateway import GatewayRequest
from app.providers.openai_provider import OpenAIProvider


API_KEY_ID = uuid.UUID(
    "383a16ba-35e9-420a-99d4-51a1ce0c1512"
)


def test_concurrent_same_idempotency_key_calls_provider_once(monkeypatch):
    provider_started = threading.Event()
    allow_provider_to_finish = threading.Event()
    provider_call_count = 0
    provider_call_lock = threading.Lock()

    async def simulated_provider_success(self, **kwargs):
        nonlocal provider_call_count

        with provider_call_lock:
            provider_call_count += 1

        provider_started.set()

        released = await asyncio.to_thread(
            allow_provider_to_finish.wait,
            15,
        )

        if not released:
            raise RuntimeError(
                "Test timed out waiting to release provider"
            )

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

    monkeypatch.setattr(
        OpenAIProvider,
        "generate",
        simulated_provider_success,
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

    idempotency_key = f"concurrent-idempotency-{uuid.uuid4()}"

    payload = {
        "model": "tb-gpt-6-astra",
        "messages": [
            {
                "role": "user",
                "content": "Test concurrent idempotency",
            }
        ],
        "max_tokens": 50,
    }

    app.dependency_overrides[get_current_tenant] = lambda: api_key

    try:
        with TestClient(app) as client:
            with ThreadPoolExecutor(max_workers=2) as executor:
                first_request = executor.submit(
                    client.post,
                    "/gateway/chat",
                    headers={"Idempotency-Key": idempotency_key},
                    json=payload,
                )

                assert provider_started.wait(timeout=10), (
                    "First request did not reach the provider"
                )

                second_response = client.post(
                    "/gateway/chat",
                    headers={"Idempotency-Key": idempotency_key},
                    json=payload,
                )

                assert second_response.status_code == 409, (
                    second_response.status_code,
                    second_response.text,
                )

                allow_provider_to_finish.set()

                first_response = first_request.result(timeout=20)

    finally:
        allow_provider_to_finish.set()
        app.dependency_overrides.pop(get_current_tenant, None)

    assert first_response.status_code == 200, first_response.text
    assert provider_call_count == 1

    with SessionLocal() as db:
        gateway_requests = (
            db.query(GatewayRequest)
            .filter(
                GatewayRequest.tenant_id == tenant_id,
                GatewayRequest.idempotency_key == idempotency_key,
            )
            .all()
        )

        assert len(gateway_requests) == 1

        gateway_request = gateway_requests[0]
        assert gateway_request.status == "success"

        reservations = (
            db.query(WalletTransaction)
            .filter(
                WalletTransaction.reference_id
                == f"{gateway_request.id}:reservation"
            )
            .all()
        )

        assert len(reservations) == 1
        assert reservations[0].status == "completed"

        wallet_after = (
            db.query(Wallet)
            .filter(Wallet.tenant_id == tenant_id)
            .one()
        )

        assert wallet_after.reserved_balance == original_reserved
        assert wallet_after.balance < original_balance
