from app.main import app
from fastapi.testclient import TestClient
import uuid

with TestClient(app) as client:
    suffix = uuid.uuid4().hex[:8]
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
    assert "api_key" not in body, "Raw key leaked!"
    assert "api_key_encrypted" not in body, "Encrypted key leaked!"
    assert body["has_api_key"] is True
    assert "••••" in body["api_key_hint"], "Hint not masked!"
    print("Secret masking: OK")
    print(f"  hint: {body['api_key_hint']}")
