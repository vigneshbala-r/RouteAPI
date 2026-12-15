import uuid
from datetime import datetime, timezone

from fastapi.testclient import TestClient

from app.main import app
from app.auth.security import get_current_user
from app.core.database import SessionLocal
from app.models.identity import User
from app.models.catalog import Provider
from app.models.provider_health import ProviderHealth


def test_admin_provider_health_authorization_and_read():
    suffix = uuid.uuid4().hex
    provider_id = None

    try:
        with TestClient(app) as client:
            response = client.get("/admin/provider-health")
            assert response.status_code == 401

            normal_user = User(
                email=f"normal-ph-{suffix}@example.invalid",
                password_hash="test-hash",
                is_active=True,
                is_platform_admin=False,
            )
            app.dependency_overrides[get_current_user] = lambda: normal_user
            response = client.get("/admin/provider-health")
            assert response.status_code == 403

            admin_user = User(
                email=f"admin-ph-{suffix}@example.invalid",
                password_hash="test-hash",
                is_active=True,
                is_platform_admin=True,
            )
            app.dependency_overrides[get_current_user] = lambda: admin_user

            # Seed provider + health row.
            with SessionLocal() as db:
                provider = Provider(
                    name=f"health-provider-{suffix}",
                    provider_type="openai_compatible",
                    base_url="https://example.invalid/v1",
                    is_active=True,
                )
                db.add(provider)
                db.commit()
                db.refresh(provider)
                provider_id = provider.id

                db.add(
                    ProviderHealth(
                        provider_id=provider.id,
                        circuit_state="open",
                        failure_count=3,
                        success_count=1,
                        generation=2,
                        opened_at=datetime.now(timezone.utc),
                        last_failure_at=datetime.now(timezone.utc),
                    )
                )
                db.commit()

            response = client.get("/admin/provider-health")
            assert response.status_code == 200, response.text
            items = response.json()
            match = [i for i in items if i["provider_id"] == str(provider_id)]
            assert len(match) == 1
            assert match[0]["provider_name"] == f"health-provider-{suffix}"
            assert match[0]["circuit_state"] == "open"
            assert match[0]["failure_count"] == 3
            assert match[0]["success_count"] == 1
            assert match[0]["generation"] == 2

            response = client.get(f"/admin/provider-health/{provider_id}")
            assert response.status_code == 200, response.text
            body = response.json()
            assert body["provider_id"] == str(provider_id)
            assert body["circuit_state"] == "open"

    finally:
        app.dependency_overrides.pop(get_current_user, None)
        if provider_id is not None:
            with SessionLocal() as db:
                db.query(ProviderHealth).filter(ProviderHealth.provider_id == provider_id).delete()
                db.query(Provider).filter(Provider.id == provider_id).delete()
                db.commit()
