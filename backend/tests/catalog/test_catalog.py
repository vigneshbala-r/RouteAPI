
import uuid
from decimal import Decimal

from fastapi.testclient import TestClient

from app.main import app
from app.core.database import SessionLocal
from app.auth.api_keys import get_current_tenant
from app.models.identity import ApiKey, Tenant
from app.models.catalog import Model, Provider, ProviderModel


def test_model_catalogue_endpoints():
    suffix = uuid.uuid4().hex

    with SessionLocal() as db:
        tenant = Tenant(
            name=f"Catalogue Test Tenant {suffix}",
            slug=f"catalogue-test-{suffix}",
        )
        db.add(tenant)
        db.flush()

        api_key = ApiKey(
            tenant_id=tenant.id,
            name="Catalogue test key",
            key_hash=f"catalogue-test-hash-{suffix}",
        )
        db.add(api_key)

        active_model = Model(
            name=f"catalogue-active-{suffix}",
            display_name="Catalogue Active Model",
            input_price=Decimal("0.10000000"),
            output_price=Decimal("0.20000000"),
            is_active=True,
        )

        inactive_model = Model(
            name=f"catalogue-inactive-{suffix}",
            display_name="Catalogue Inactive Model",
            input_price=Decimal("0.30000000"),
            output_price=Decimal("0.40000000"),
            is_active=False,
        )

        provider = Provider(
            name=f"catalogue-provider-{suffix}",
            provider_type="openai_compatible",
            base_url="https://example.invalid/v1",
            is_active=True,
        )

        db.add_all([active_model, inactive_model, provider])
        db.flush()

        provider_mapping = ProviderModel(
            provider_id=provider.id,
            model_id=active_model.id,
            provider_model_name="internal-upstream-model",
            priority=1,
            is_active=True,
        )
        db.add(provider_mapping)

        tenant_id = tenant.id
        api_key_id = api_key.id
        active_model_id = active_model.id
        inactive_model_id = inactive_model.id
        provider_id = provider.id
        provider_mapping_id = provider_mapping.id

        db.commit()
        db.refresh(api_key)

    app.dependency_overrides[get_current_tenant] = lambda: api_key

    try:
        with TestClient(app) as client:
            # List active models.
            response = client.get("/models")
            assert response.status_code == 200, response.text

            result = response.json()
            assert result["object"] == "list"

            models = result["data"]
            model_ids = [item["id"] for item in models]

            assert str(active_model_id) in model_ids
            assert str(inactive_model_id) not in model_ids

            active_item = next(
                item for item in models
                if item["id"] == str(active_model_id)
            )

            assert active_item["name"] == f"catalogue-active-{suffix}"
            assert active_item["display_name"] == "Catalogue Active Model"
            assert Decimal(active_item["input_price"]) == Decimal("0.10000000")
            assert Decimal(active_item["output_price"]) == Decimal("0.20000000")

            # Retrieve one active model.
            detail_response = client.get(
                f"/models/{active_model_id}"
            )
            assert detail_response.status_code == 200

            detail = detail_response.json()
            assert detail["id"] == str(active_model_id)
            assert detail["display_name"] == "Catalogue Active Model"

            # Provider internals must not be exposed.
            response_text = response.text + detail_response.text
            assert "internal-upstream-model" not in response_text
            assert "example.invalid" not in response_text
            assert "provider_model_name" not in response_text

            # Inactive model must not be retrievable.
            inactive_response = client.get(
                f"/models/{inactive_model_id}"
            )
            assert inactive_response.status_code == 404

            # Unknown model must return 404.
            missing_response = client.get(
                f"/models/{uuid.uuid4()}"
            )
            assert missing_response.status_code == 404

    finally:
        app.dependency_overrides.pop(get_current_tenant, None)

        with SessionLocal() as db:
            db.query(ProviderModel).filter(
                ProviderModel.model_id == active_model_id
            ).delete(synchronize_session=False)

            db.query(Model).filter(
                Model.id.in_([active_model_id, inactive_model_id])
            ).delete(synchronize_session=False)

            db.query(Provider).filter(
                Provider.id == provider_id
            ).delete(synchronize_session=False)

            db.query(ApiKey).filter(
                ApiKey.id == api_key_id
            ).delete(synchronize_session=False)

            db.query(Tenant).filter(
                Tenant.id == tenant_id
            ).delete(synchronize_session=False)

            db.commit()
