import uuid

from fastapi.testclient import TestClient

import app.api.admin_catalog as admin_catalog_module
from app.auth.security import get_current_user
from app.core.database import SessionLocal
from app.main import app
from app.models.catalog import Provider, ProviderConfigAudit
from app.models.identity import User
from app.providers.factory import create_provider
from app.services.provider_connectivity import ConnectivityResult
from app.services.provider_secrets import decrypt_secret


def _admin_override(email: str):
    user = User(
        email=email,
        password_hash="test-hash",
        is_active=True,
        is_platform_admin=True,
    )
    app.dependency_overrides[get_current_user] = lambda: user


def _cleanup(provider_id):
    if provider_id is None:
        return
    with SessionLocal() as db:
        db.query(ProviderConfigAudit).filter(
            ProviderConfigAudit.provider_id == provider_id
        ).delete(synchronize_session=False)
        db.query(Provider).filter(Provider.id == provider_id).delete(
            synchronize_session=False
        )
        db.commit()


def test_provider_secret_lifecycle_never_returns_secrets(monkeypatch):
    suffix = uuid.uuid4().hex
    provider_id = None
    original_secret = f"sk-original-{suffix}"
    rotated_secret = f"sk-rotated-{suffix}"

    _admin_override(f"provider-admin-{suffix}@example.invalid")

    try:
        with TestClient(app) as client:
            response = client.post(
                "/admin/catalog/providers",
                json={
                    "name": f"secure-provider-{suffix}",
                    "provider_type": "openai_compatible",
                    "base_url": "https://secure.example.invalid/v1",
                    "api_key": original_secret,
                },
            )
            assert response.status_code == 201, response.text
            body = response.json()
            provider_id = body["id"]

            assert "api_key" not in body
            assert "api_key_encrypted" not in body
            assert body["has_api_key"] is True
            assert body["api_key_hint"] == f"••••{original_secret[-4:]}"
            assert body["secret_version"] == 1
            assert original_secret not in response.text

            with SessionLocal() as db:
                row = db.query(Provider).filter(Provider.id == provider_id).one()
                assert row.api_key_encrypted != original_secret
                assert decrypt_secret(row.api_key_encrypted) == original_secret

            response = client.get(f"/admin/catalog/providers/{provider_id}")
            assert response.status_code == 200
            assert original_secret not in response.text

            response = client.patch(
                f"/admin/catalog/providers/{provider_id}",
                json={"name": f"secure-provider-renamed-{suffix}"},
            )
            assert response.status_code == 200, response.text
            assert response.json()["secret_version"] == 1

            response = client.post(
                f"/admin/catalog/providers/{provider_id}/rotate-secret",
                json={"api_key": rotated_secret},
            )
            assert response.status_code == 200, response.text
            rotated_body = response.json()
            assert rotated_body["secret_version"] == 2
            assert rotated_body["api_key_hint"] == f"••••{rotated_secret[-4:]}"
            assert original_secret not in response.text
            assert rotated_secret not in response.text

            with SessionLocal() as db:
                row = db.query(Provider).filter(Provider.id == provider_id).one()
                provider = create_provider(row)
                assert provider.api_key == rotated_secret

            async def fake_connectivity_check(record):
                return ConnectivityResult(ok=True, status_code=200, latency_ms=12)

            monkeypatch.setattr(
                admin_catalog_module,
                "check_provider_connectivity",
                fake_connectivity_check,
            )
            response = client.post(
                f"/admin/catalog/providers/{provider_id}/connectivity-check"
            )
            assert response.status_code == 200, response.text
            assert response.json()["ok"] is True

            response = client.post(
                f"/admin/catalog/providers/{provider_id}/deactivate"
            )
            assert response.status_code == 200, response.text
            assert response.json()["is_active"] is False

            response = client.get(f"/admin/catalog/providers/{provider_id}/audit")
            assert response.status_code == 200, response.text
            audit_text = response.text
            actions = [item["action"] for item in response.json()]
            assert "created" in actions
            assert "updated" in actions
            assert "secret_rotated" in actions
            assert "connectivity_checked" in actions
            assert "deactivated" in actions
            assert original_secret not in audit_text
            assert rotated_secret not in audit_text
    finally:
        app.dependency_overrides.pop(get_current_user, None)
        _cleanup(provider_id)


def test_provider_env_var_secret_and_admin_validation(monkeypatch):
    suffix = uuid.uuid4().hex
    provider_id = None
    env_var = f"TEST_PROVIDER_KEY_{suffix.upper()}"
    monkeypatch.setenv(env_var, "sk-from-env-secure")

    _admin_override(f"provider-admin-validation-{suffix}@example.invalid")

    try:
        with TestClient(app) as client:
            base_payload = {
                "name": f"env-provider-{suffix}",
                "provider_type": "openai_compatible",
                "base_url": "https://env.example.invalid/v1",
            }

            invalid_payloads = [
                {**base_payload, "api_key": "sk-test-key", "provider_type": "unknown"},
                {**base_payload, "api_key": "sk-test-key", "base_url": "ftp://example.invalid"},
                {**base_payload, "api_key": "sk-test-key", "base_url": "https://user:pass@example.invalid"},
                base_payload,
                {**base_payload, "api_key": "sk-test-key", "api_key_env_var": env_var},
                {**base_payload, "api_key_env_var": "lowercase-name"},
            ]
            for payload in invalid_payloads:
                response = client.post("/admin/catalog/providers", json=payload)
                assert response.status_code == 422, response.text

            response = client.post(
                "/admin/catalog/providers",
                json={**base_payload, "api_key_env_var": env_var},
            )
            assert response.status_code == 201, response.text
            body = response.json()
            provider_id = body["id"]
            assert body["has_api_key"] is True
            assert "api_key" not in body
            assert body["api_key_env_var"] == env_var

            with SessionLocal() as db:
                row = db.query(Provider).filter(Provider.id == provider_id).one()
                assert row.api_key_encrypted is None
                provider = create_provider(row)
                assert provider.api_key == "sk-from-env-secure"

            response = client.post(
                f"/admin/catalog/providers/{provider_id}/rotate-secret",
                json={"api_key": "sk-rotated-from-env"},
            )
            assert response.status_code == 200, response.text
            assert response.json()["api_key_env_var"] is None
            assert response.json()["secret_version"] == 2
    finally:
        app.dependency_overrides.pop(get_current_user, None)
        _cleanup(provider_id)
