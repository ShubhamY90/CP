"""Health checks, request ids and the agent rate limit (no Firebase credentials needed)."""
import json
import logging

import pytest
from fastapi.testclient import TestClient

from app.core import ratelimit
from app.core.logging import JsonFormatter, RequestIdFilter, request_id_var
from app.main import app

client = TestClient(app)


def test_live_needs_no_dependencies():
    r = client.get("/health/live")
    assert r.status_code == 200
    body = r.json()
    assert body["status"] == "ok" and body["service"] == "claimpilot-api"
    assert {"version", "git_sha", "uptime_s"} <= body.keys()


def test_legacy_health_names_still_answer():
    for path in ("/health", "/api/health"):
        assert client.get(path).json()["status"] == "ok"


def test_ready_reports_each_check_and_fails_without_firestore(monkeypatch):
    from app.api import health
    from app.core import firebase_auth
    monkeypatch.setattr(firebase_auth, "db", None)
    health._cache.update(at=0.0, firestore=None)
    r = client.get("/health/ready")
    assert r.status_code == 503
    checks = r.json()["checks"]
    assert checks["firestore"]["ok"] is False
    assert checks["knowledge_index"]["ok"] is True and checks["knowledge_index"]["chunks"] > 0
    assert checks["llm"]["mode"] in {"deterministic", "llm", "breaker_open"}
    assert "warm" in checks["sensor_model"]


def test_ready_is_green_when_firestore_answers(monkeypatch):
    from app.api import health
    monkeypatch.setattr(health, "_check_firestore", lambda: {"ok": True, "ms": 1.0})
    health._cache.update(at=0.0, firestore=None)
    r = client.get("/health/ready")
    assert r.status_code == 200 and r.json()["status"] == "ok"
    health._cache.update(at=0.0, firestore=None)


def test_request_id_is_generated_and_echoed():
    r = client.get("/health/live")
    assert len(r.headers["x-request-id"]) == 32
    r = client.get("/health/live", headers={"X-Request-ID": "abc-123"})
    assert r.headers["x-request-id"] == "abc-123"
    # Values that could break log parsing are replaced, not echoed.
    r = client.get("/health/live", headers={"X-Request-ID": "bad id\"{"})
    assert r.headers["x-request-id"] != "bad id\"{"


def test_json_log_lines_carry_the_request_id():
    record = logging.makeLogRecord({"name": "t", "levelname": "INFO", "msg": "hello %s", "args": ("x",),
                                    "run_id": "r1"})
    token = request_id_var.set("req-9")
    try:
        RequestIdFilter().filter(record)
    finally:
        request_id_var.reset(token)
    line = json.loads(JsonFormatter().format(record))
    assert line["msg"] == "hello x" and line["request_id"] == "req-9" and line["run_id"] == "r1"


@pytest.fixture
def tight_limits(monkeypatch):
    monkeypatch.setattr(ratelimit, "user_limiter", ratelimit.SlidingWindow(2, 60))
    monkeypatch.setattr(ratelimit, "ip_limiter", ratelimit.SlidingWindow(100, 60))
    yield
    ratelimit.user_limiter.reset()


def test_agent_request_is_rate_limited_per_caller(tight_limits):
    a = {"Authorization": "Bearer token-a"}
    # No real token: the route answers 401/403, but every attempt still counts.
    codes = [client.post("/api/agents/request", json={"text": "hello there"}, headers=a).status_code
             for _ in range(3)]
    assert 429 not in codes[:2] and codes[2] == 429
    r = client.post("/api/agents/request", json={"text": "hello there"}, headers=a)
    assert r.status_code == 429 and int(r.headers["retry-after"]) >= 1
    assert "x-request-id" in r.headers
    # Another caller has their own budget; other routes are not limited.
    b = {"Authorization": "Bearer token-b"}
    assert client.post("/api/agents/request", json={"text": "hello there"}, headers=b).status_code != 429
    assert client.get("/api/agents/status", headers=a).status_code != 429


def test_ip_limit_stops_token_rotation(monkeypatch):
    monkeypatch.setattr(ratelimit, "user_limiter", ratelimit.SlidingWindow(100, 60))
    monkeypatch.setattr(ratelimit, "ip_limiter", ratelimit.SlidingWindow(3, 60))
    codes = [client.post("/api/agents/run", json={}, headers={"Authorization": f"Bearer t{i}"}).status_code
             for i in range(4)]
    assert codes[3] == 429 and 429 not in codes[:3]


def test_parse_limit():
    assert ratelimit.parse_limit("10/minute") == (10, 60.0)
    assert ratelimit.parse_limit("5/s") == (5, 1.0)
    assert ratelimit.parse_limit("off")[0] == 0
