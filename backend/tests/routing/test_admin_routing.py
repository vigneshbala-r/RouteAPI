
import uuid

from fastapi.testclient import TestClient

from app.main import app
from app.core.database import SessionLocal
from app.auth.security import get_current_user
from app.models.identity import User, Tenant
from app.models.catalog import (
    Provider,
    Model,
    ProviderModel,
    ProviderConfigAudit,
)
from app.models.routing import RoutingPolicy, RoutingPolicyModel


def test_admin_routing_authorization():
    try:
        with TestClient(app) as client:
            # Unauthenticated request.
            response = client.get("/admin/routing/policies")
            assert response.status_code == 401

            # Normal user must be rejected.
            normal_user = User(
                email=f"normal-{uuid.uuid4().hex}@example.invalid",
                password_hash="test-hash",
                is_active=True,
                is_platform_admin=False,
            )

            app.dependency_overrides[get_current_user] = (
                lambda: normal_user
            )

            response = client.get("/admin/routing/policies")
            assert response.status_code == 403

            # Platform admin must be allowed.
            admin_user = User(
                email=f"admin-{uuid.uuid4().hex}@example.invalid",
                password_hash="test-hash",
                is_active=True,
                is_platform_admin=True,
            )

            app.dependency_overrides[get_current_user] = (
                lambda: admin_user
            )

            response = client.get("/admin/routing/policies")
            assert response.status_code == 200

    finally:
        app.dependency_overrides.pop(get_current_user, None)


def test_admin_routing_policy_and_mapping_crud():
    suffix = uuid.uuid4().hex

    tenant_id = None
    provider_id = None
    model_id = None
    provider_model_id = None
    policy_id = None

    admin_user = User(
        email=f"routing-admin-{suffix}@example.invalid",
        password_hash="test-hash",
        is_active=True,
        is_platform_admin=True,
    )

    app.dependency_overrides[get_current_user] = lambda: admin_user

    try:
        # Create an isolated tenant for this test.
        with SessionLocal() as db:
            tenant = Tenant(
                name=f"Routing Test Tenant {suffix}",
                slug=f"routing-test-{suffix}",
                is_active=True,
            )
            db.add(tenant)
            db.commit()
            db.refresh(tenant)
            tenant_id = tenant.id

        with TestClient(app) as client:
            # Create provider.
            response = client.post(
                "/admin/catalog/providers",
                json={
                    "name": f"routing-provider-{suffix}",
                    "provider_type": "openai_compatible",
                    "base_url": "https://example.invalid/v1",
                    "api_key": "test-routing-provider-secret",
                },
            )
            assert response.status_code == 201, response.text
            provider_id = response.json()["id"]

            # Create model.
            response = client.post(
                "/admin/catalog/models",
                json={
                    "name": f"routing-model-{suffix}",
                    "display_name": "Routing Test Model",
                    "input_price": "0.10000000",
                    "output_price": "0.20000000",
                },
            )
            assert response.status_code == 201, response.text
            model_id = response.json()["id"]

            # Create provider-model mapping.
            response = client.post(
                "/admin/catalog/provider-models",
                json={
                    "provider_id": provider_id,
                    "model_id": model_id,
                    "provider_model_name": f"internal-{suffix}",
                    "priority": 1,
                },
            )
            assert response.status_code == 201, response.text
            provider_model_id = response.json()["id"]

            # Create tenant routing policy.
            policy_payload = {
                "tenant_id": str(tenant_id),
                "name": f"routing-policy-{suffix}",
                "strategy": "priority",
                "is_active": True,
            }

            response = client.post(
                "/admin/routing/policies",
                json=policy_payload,
            )
            assert response.status_code == 201, response.text

            policy = response.json()
            policy_id = policy["id"]

            assert policy["tenant_id"] == str(tenant_id)
            assert policy["strategy"] == "priority"

            # Another active policy for the same tenant must conflict.
            response = client.post(
                "/admin/routing/policies",
                json={
                    **policy_payload,
                    "name": f"duplicate-policy-{suffix}",
                },
            )
            assert response.status_code == 409

            # List policies.
            response = client.get("/admin/routing/policies")
            assert response.status_code == 200
            assert any(
                item["id"] == policy_id
                for item in response.json()
            )

            # Retrieve policy.
            response = client.get(
                f"/admin/routing/policies/{policy_id}"
            )
            assert response.status_code == 200
            assert response.json()["id"] == policy_id

            # Update policy.
            response = client.patch(
                f"/admin/routing/policies/{policy_id}",
                json={"name": f"updated-policy-{suffix}"},
            )
            assert response.status_code == 200
            assert response.json()["name"] == f"updated-policy-{suffix}"

            # Explicit null values must be rejected.
            response = client.patch(
                f"/admin/routing/policies/{policy_id}",
                json={"name": None},
            )
            assert response.status_code == 422

            # Add provider-model mapping to policy.
            mapping_payload = {
                "provider_model_id": provider_model_id,
                "priority": 1,
                "is_enabled": True,
            }

            response = client.post(
                f"/admin/routing/policies/{policy_id}/models",
                json=mapping_payload,
            )
            assert response.status_code == 201, response.text
            mapping_id = response.json()["id"]

            # Duplicate policy mapping must conflict.
            response = client.post(
                f"/admin/routing/policies/{policy_id}/models",
                json=mapping_payload,
            )
            assert response.status_code == 409

            # List policy mappings.
            response = client.get(
                f"/admin/routing/policies/{policy_id}/models"
            )
            assert response.status_code == 200
            assert any(
                item["id"] == mapping_id
                for item in response.json()
            )

            # Update policy mapping.
            response = client.patch(
                f"/admin/routing/policies/{policy_id}/models/{mapping_id}",
                json={"priority": 2, "is_enabled": False},
            )
            assert response.status_code == 200
            assert response.json()["priority"] == 2
            assert response.json()["is_enabled"] is False

            # Delete policy mapping.
            response = client.delete(
                f"/admin/routing/policies/{policy_id}/models/{mapping_id}"
            )
            assert response.status_code == 204

            # Confirm mapping is gone.
            response = client.get(
                f"/admin/routing/policies/{policy_id}/models"
            )
            assert response.status_code == 200
            assert not any(
                item["id"] == mapping_id
                for item in response.json()
            )

    finally:
        app.dependency_overrides.pop(get_current_user, None)

        with SessionLocal() as db:
            if policy_id:
                db.query(RoutingPolicyModel).filter(
                    RoutingPolicyModel.routing_policy_id == policy_id
                ).delete(synchronize_session=False)

                db.query(RoutingPolicy).filter(
                    RoutingPolicy.id == policy_id
                ).delete(synchronize_session=False)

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

            if tenant_id:
                db.query(Tenant).filter(
                    Tenant.id == tenant_id
                ).delete(synchronize_session=False)

            db.commit()
