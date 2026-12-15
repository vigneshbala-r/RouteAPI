import uuid
from decimal import Decimal

from fastapi.testclient import TestClient

from app.main import app
from app.core.database import SessionLocal
from app.auth.api_keys import get_current_tenant
from app.models.identity import ApiKey, Tenant
from app.models.catalog import Model
from app.models.billing import Wallet, WalletTransaction
from app.models.gateway import GatewayRequest, UsageRecord


def test_analytics_endpoints_and_tenant_isolation():
    suffix = uuid.uuid4().hex

    with SessionLocal() as db:
        model = (
            db.query(Model)
            .filter(Model.name == "tb-gpt-6-astra")
            .one()
        )

        tenant = Tenant(
            name=f"Analytics Test Tenant {suffix}",
            slug=f"analytics-test-{suffix}",
        )
        db.add(tenant)
        db.flush()

        api_key = ApiKey(
            tenant_id=tenant.id,
            name="Analytics test key",
            key_hash=f"analytics-test-hash-{suffix}",
        )
        db.add(api_key)
        db.flush()

        wallet = Wallet(
            tenant_id=tenant.id,
            currency="INR",
            balance=Decimal("10.00"),
            reserved_balance=Decimal("0"),
        )
        db.add(wallet)
        db.flush()

        requests = []

        for status in ["success", "failed", "unknown", "pending"]:
            request = GatewayRequest(
                tenant_id=tenant.id,
                api_key_id=api_key.id,
                model_id=model.id,
                idempotency_key=f"analytics-{status}-{suffix}",
                request_hash="test-hash",
                status=status,
            )
            db.add(request)
            requests.append(request)

        db.flush()

        usage = UsageRecord(
            request_id=requests[0].id,
            input_tokens=12,
            output_tokens=8,
            total_cost=Decimal("0.0123"),
        )
        db.add(usage)

        debit = WalletTransaction(
            wallet_id=wallet.id,
            transaction_type="debit",
            amount=Decimal("0.0123"),
            status="completed",
            reference_id=f"analytics-test-debit-{suffix}",
        )
        db.add(debit)

        tenant_id = tenant.id
        api_key_id = api_key.id
        request_ids = [request.id for request in requests]
        debit_reference = debit.reference_id

        db.commit()
        db.refresh(api_key)

    app.dependency_overrides[get_current_tenant] = lambda: api_key

    try:
        with TestClient(app) as client:
            overview_response = client.get("/analytics/overview")
            assert overview_response.status_code == 200, overview_response.text

            overview = overview_response.json()

            assert overview["total_requests"] == 4
            assert overview["successful_requests"] == 1
            assert overview["failed_requests"] == 1
            assert overview["unknown_requests"] == 1
            assert overview["pending_requests"] == 1

            assert overview["total_input_tokens"] == 12
            assert overview["total_output_tokens"] == 8
            assert overview["total_tokens"] == 20

            assert Decimal(overview["total_cost_inr"]) == Decimal("0.0123")
            assert Decimal(overview["wallet_spending_inr"]) == Decimal("0.0123")

            models_response = client.get("/analytics/models")
            assert models_response.status_code == 200, models_response.text

            models = models_response.json()["models"]

            assert len(models) == 1

            model_stats = models[0]

            assert model_stats["model"] == "tb-gpt-6-astra"
            assert model_stats["total_requests"] == 4
            assert model_stats["successful_requests"] == 1
            assert model_stats["input_tokens"] == 12
            assert model_stats["output_tokens"] == 8
            assert model_stats["total_tokens"] == 20
            assert Decimal(model_stats["total_cost_inr"]) == Decimal("0.0123")

            daily_response = client.get("/analytics/daily")
            assert daily_response.status_code == 200, daily_response.text

            daily = daily_response.json()["daily_usage"]

            assert len(daily) == 1

            daily_stats = daily[0]

            assert daily_stats["total_requests"] == 4
            assert daily_stats["successful_requests"] == 1
            assert daily_stats["failed_requests"] == 1
            assert daily_stats["unknown_requests"] == 1
            assert daily_stats["input_tokens"] == 12
            assert daily_stats["output_tokens"] == 8
            assert daily_stats["total_tokens"] == 20

    finally:
        app.dependency_overrides.pop(get_current_tenant, None)

        with SessionLocal() as db:
            db.query(UsageRecord).filter(
                UsageRecord.request_id.in_(request_ids)
            ).delete(synchronize_session=False)

            db.query(WalletTransaction).filter(
                WalletTransaction.reference_id == debit_reference
            ).delete(synchronize_session=False)

            db.query(GatewayRequest).filter(
                GatewayRequest.id.in_(request_ids)
            ).delete(synchronize_session=False)

            db.query(Wallet).filter(
                Wallet.tenant_id == tenant_id
            ).delete(synchronize_session=False)

            db.query(ApiKey).filter(
                ApiKey.id == api_key_id
            ).delete(synchronize_session=False)

            db.query(Tenant).filter(
                Tenant.id == tenant_id
            ).delete(synchronize_session=False)

            db.commit()
