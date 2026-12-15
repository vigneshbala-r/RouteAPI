
import uuid

from fastapi.testclient import TestClient

from app.main import app
from app.core.database import SessionLocal
from app.auth.security import get_current_user
from app.models.identity import User
from app.models.catalog import (
    Provider,
    Model,
    ProviderModel,
    ProviderConfigAudit,
)


def test_admin_catalog_authorization():
    try:
        with TestClient(app) as client:
            # Unauthenticated request.
            response = client.get("/admin/catalog/providers")
            assert response.status_code == 401

            # Normal user must be rejected.
            normal_user = User(
                email="normal-admin-test@example.invalid",
                password_hash="test-hash",
                is_active=True,
                is_platform_admin=False,
            )

            app.dependency_overrides[get_current_user] = (
                lambda: normal_user
            )

            response = client.get("/admin/catalog/providers")
            assert response.status_code == 403

            # Platform admin must be allowed.
            admin_user = User(
                email="platform-admin-test@example.invalid",
                password_hash="test-hash",
                is_active=True,
                is_platform_admin=True,
            )

            app.dependency_overrides[get_current_user] = (
                lambda: admin_user
            )

            response = client.get("/admin/catalog/providers")
            assert response.status_code == 200

    finally:
        app.dependency_overrides.pop(get_current_user, None)


def test_admin_catalog_crud():
    suffix = uuid.uuid4().hex

    provider_id = None
    model_id = None

    admin_user = User(
        email=f"admin-{suffix}@example.invalid",
        password_hash="test-hash",
        is_active=True,
        is_platform_admin=True,
    )

    app.dependency_overrides[get_current_user] = lambda: admin_user

    try:
        with TestClient(app) as client:
            # Create provider.
            provider_payload = {
                "name": f"admin-provider-{suffix}",
                "provider_type": "openai_compatible",
                "base_url": "https://example.invalid/v1",
                "api_key": "test-admin-provider-secret",
            }

            response = client.post(
                "/admin/catalog/providers",
                json=provider_payload,
            )
            assert response.status_code == 201, response.text

            provider = response.json()
            provider_id = provider["id"]

            # Duplicate provider must be rejected.
            response = client.post(
                "/admin/catalog/providers",
                json=provider_payload,
            )
            assert response.status_code == 409

            # List providers.
            response = client.get("/admin/catalog/providers")
            assert response.status_code == 200
            assert any(
                item["id"] == provider_id
                for item in response.json()
            )

            # Create model.
            model_payload = {
                "name": f"admin-model-{suffix}",
                "display_name": "Admin Test Model",
                "input_price": "0.10000000",
                "output_price": "0.20000000",
            }

            response = client.post(
                "/admin/catalog/models",
                json=model_payload,
            )
            assert response.status_code == 201, response.text

            model = response.json()
            model_id = model["id"]

            # Duplicate model must be rejected.
            response = client.post(
                "/admin/catalog/models",
                json=model_payload,
            )
            assert response.status_code == 409

            # Update model.
            response = client.patch(
                f"/admin/catalog/models/{model_id}",
                json={"display_name": "Updated Admin Model"},
            )
            assert response.status_code == 200
            assert response.json()["display_name"] == "Updated Admin Model"

            # Explicit null values must be rejected.
            response = client.patch(
                f"/admin/catalog/models/{model_id}",
                json={"display_name": None},
            )
            assert response.status_code == 422

            # Create provider-model mapping.
            mapping_payload = {
                "provider_id": provider_id,
                "model_id": model_id,
                "provider_model_name": "internal-test-model",
                "priority": 1,
            }

            response = client.post(
                "/admin/catalog/provider-models",
                json=mapping_payload,
            )
            assert response.status_code == 201, response.text

            # Duplicate mapping must be rejected.
            response = client.post(
                "/admin/catalog/provider-models",
                json=mapping_payload,
            )
            assert response.status_code == 409

            # List mappings.
            response = client.get("/admin/catalog/provider-models")
            assert response.status_code == 200
            assert any(
                item["provider_id"] == provider_id
                and item["model_id"] == model_id
                for item in response.json()
            )

    finally:
        app.dependency_overrides.pop(get_current_user, None)

        with SessionLocal() as db:
            if provider_id:
                db.query(ProviderModel).filter(
                    ProviderModel.provider_id == provider_id
                ).delete(synchronize_session=False)

            if model_id:
                db.query(ProviderModel).filter(
                    ProviderModel.model_id == model_id
                ).delete(synchronize_session=False)

                db.query(Model).filter(
                    Model.id == model_id
                ).delete(synchronize_session=False)

            if provider_id:
                db.query(ProviderConfigAudit).filter(
                    ProviderConfigAudit.provider_id == provider_id
                ).delete(synchronize_session=False)
                db.query(Provider).filter(
                    Provider.id == provider_id
                ).delete(synchronize_session=False)

            db.commit()
