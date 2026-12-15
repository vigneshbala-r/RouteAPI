import uuid

from fastapi.testclient import TestClient

from app.auth.security import get_current_user
from app.core.database import SessionLocal
from app.main import app
from app.models.identity import Tenant, User
from app.models.rate_limit import RateLimitPolicy


def test_admin_rate_limit_policy_crud():
    suffix = uuid.uuid4().hex
    tenant_id = None
    policy_id = None

    try:
        with TestClient(app) as client:
            response = client.get("/admin/rate-limits")
            assert response.status_code == 401

            normal_user = User(
                email=f"normal-rl-{suffix}@example.invalid",
                password_hash="test-hash",
                is_active=True,
                is_platform_admin=False,
            )
            app.dependency_overrides[get_current_user] = lambda: normal_user
            response = client.get("/admin/rate-limits")
            assert response.status_code == 403

            admin_user = User(
                email=f"admin-rl-{suffix}@example.invalid",
                password_hash="test-hash",
                is_active=True,
                is_platform_admin=True,
            )
            app.dependency_overrides[get_current_user] = lambda: admin_user

            with SessionLocal() as db:
                tenant = Tenant(
                    name=f"Rate Limit Tenant {suffix}",
                    slug=f"rate-limit-{suffix}",
                    is_active=True,
                )
                db.add(tenant)
                db.commit()
                db.refresh(tenant)
                tenant_id = tenant.id

            payload = {
                "name": f"tenant-policy-{suffix}",
                "tenant_id": str(tenant_id),
                "requests_per_minute": 12,
                "requests_per_day": 1200,
                "tokens_per_minute": 24000,
                "tokens_per_day": 480000,
                "max_concurrent_requests": 4,
                "is_active": True,
            }

            response = client.post("/admin/rate-limits", json=payload)
            assert response.status_code == 201, response.text
            body = response.json()
            policy_id = body["id"]
            assert body["requests_per_minute"] == 12
            assert body["tenant_id"] == str(tenant_id)

            response = client.post("/admin/rate-limits", json=payload)
            assert response.status_code == 409

            response = client.get("/admin/rate-limits")
            assert response.status_code == 200
            assert any(item["id"] == policy_id for item in response.json())

            response = client.get(f"/admin/rate-limits/{policy_id}")
            assert response.status_code == 200
            assert response.json()["requests_per_day"] == 1200

            response = client.patch(
                f"/admin/rate-limits/{policy_id}",
                json={"requests_per_day": 900},
            )
            assert response.status_code == 200, response.text
            assert response.json()["requests_per_day"] == 900

            response = client.post(
                "/admin/rate-limits",
                json={
                    "name": f"invalid-{suffix}",
                    "api_key_id": str(uuid.uuid4()),
                },
            )
            assert response.status_code == 422

            response = client.delete(f"/admin/rate-limits/{policy_id}")
            assert response.status_code == 204
            policy_id = None

            response = client.get(f"/admin/rate-limits/{policy_id or uuid.uuid4()}")
            assert response.status_code == 404
    finally:
        app.dependency_overrides.pop(get_current_user, None)
        with SessionLocal() as db:
            if policy_id is not None:
                db.query(RateLimitPolicy).filter(RateLimitPolicy.id == policy_id).delete()
            if tenant_id is not None:
                db.query(Tenant).filter(Tenant.id == tenant_id).delete()
            db.commit()
