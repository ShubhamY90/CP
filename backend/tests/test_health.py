from fastapi.testclient import TestClient

from app.main import app


def test_health():
    r = TestClient(app).get("/api/health")
    assert r.status_code == 200
    assert r.json()["status"] == "ok"


def test_keepalive_answers_get_and_head():
    from fastapi.testclient import TestClient
    from app.main import app

    client = TestClient(app)
    assert client.get("/health/keepalive").json() == {"status": "ok"}
    assert client.head("/health/keepalive").status_code == 200
