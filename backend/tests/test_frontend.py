from fastapi.testclient import TestClient

from app.main import app


def test_frontend_dashboard_is_served():
    with TestClient(app) as client:
        index = client.get("/ui/")
        assert index.status_code == 200, index.text
        assert "RouteAPI" in index.text

        script = client.get("/ui/app.js")
        assert script.status_code == 200

        styles = client.get("/ui/styles.css")
        assert styles.status_code == 200
