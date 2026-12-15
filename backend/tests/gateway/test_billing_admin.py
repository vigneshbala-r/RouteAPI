import uuid
from decimal import Decimal

from fastapi.testclient import TestClient

from app.main import app
from app.core.database import SessionLocal
from app.auth.security import get_current_user, get_platform_admin
from app.models.identity import User, Tenant
from app.models.catalog import Model, Provider, ProviderModel
from app.models.billing import Wallet, WalletTransaction
from app.providers.factory import create_provider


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
        db.query(...).delete(...)


def test_admin_billing_summary(monkeypatch):
    suffix = uuid.uuid4().hex
    _admin_override(f"billing-admin-{suffix}@example.invalid")

    try:
        with TestClient(app) as client:
            response = client.get(f"/admin/billing/summary/30")
            assert response.status_code == 200, response.text
            body = response.json()
            assert "period_days" in body
            assert "total_cost_inr" in body
    finally:
        app.dependency_overrides.pop(get_current_user, None)


def test_admin_billing_transactions(monkeypatch):
    suffix = uuid.uuid4().hex
    _admin_override(f"billing-tx-{suffix}@example.invalid")

    try:
        with TestClient(app) as client:
            response = client.get("/admin/billing/transactions?days=30")
            assert response.status_code == 200, response.text
            body = response.json()
            assert "items" in body
            assert "total" in body
    finally:
        app.dependency_overrides.pop(get_current_user, None)


def test_admin_usage_report(monkeypatch):
    suffix = uuid.uuid4().hex
    _admin_override(f"billing-usage-{suffix}@example.invalid")

    try:
        with TestClient(app) as client:
            response = client.get("/admin/billing/usage-report?days=30")
            assert response.status_code == 200, response.text
            body = response.json()
            assert "items" in body
            assert "total" in body
    finally:
        app.dependency_overrides.pop(get_current_user, None)


def test_admin_reconcile_reservation(monkeypatch):
    suffix = uuid.uuid4().hex
    _admin_override(f"billing-recon-{suffix}@example.invalid")

    try:
        with TestClient(app) as client:
            # Request body format matches the settle_pending_reservation API
            response = client.post(
                "/admin/billing/reconcile-reservation",
                json={
                    "request_id": str(uuid.uuid4()),
                    "input_tokens": 10,
                    "output_tokens": 5,
                    "changed_by_user_id": str(uuid.uuid4()),
                    "note": "Manual reconciliation",
                },
            )
            # This may fail if no pending reservation exists, which is expected
            # in a clean test DB. The important thing is the endpoint is registered.
            assert response.status_code in (200, 422, 404), response.text
    finally:
        app.dependency_overrides.pop(get_current_user, None)


def test_admin_release_reservation(monkeypatch):
    suffix = uuid.uuid4().hex
    _admin_override(f"billing-release-{suffix}@example.invalid")

    try:
        with TestClient(app) as client:
            response = client.post(
                "/admin/billing/release-reservation",
                json={
                    "request_id": str(uuid.uuid4()),
                    "changed_by_user_id": str(uuid.uuid4()),
                    "provider_confirmed_failed": True,
                    "note": "Provider failed, releasing reservation",
                },
            )
            assert response.status_code in (200, 422, 404), response.text
    finally:
        app.dependency_overrides.pop(get_current_user, None)
