import os
from cryptography.fernet import Fernet

# Generate a valid Fernet key
fernet_key = Fernet.generate_key().decode()
os.environ["PROVIDER_SECRET_ENCRYPTION_KEY"] = fernet_key

from fastapi.testclient import TestClient
from app.main import app
from app.auth.security import get_current_user
from app.models.identity import User
import uuid

# Override with platform admin
suffix = uuid.uuid4().hex[:8]
user = User(
    email=f"admin-{suffix}@example.invalid",
    password_hash="test-hash",
    is_active=True,
    is_platform_admin=True,
)
app.dependency_overrides[get_current_user] = lambda: user

with TestClient(app) as client:
    r = client.post(
        "/admin/catalog/providers",
        json={
            "name": f"secret-test-{suffix}",
            "provider_type": "openai_compatible",
            "base_url": "https://example.invalid/v1",
            "api_key": "sk-live-abcdefghijklmnopqrstuvwxyz123456",
        },
    )
    body = r.json()
    print("Response keys:", list(body.keys()))
    print("Body:", body)

# Clean up
app.dependency_overrides.pop(get_current_user, None)
if "PROVIDER_SECRET_ENCRYPTION_KEY" in os.environ:
    del os.environ["PROVIDER_SECRET_ENCRYPTION_KEY"]
