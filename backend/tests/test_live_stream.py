"""Live view of the agents: every node and tool call is streamed as it happens (Command Centre)."""
import importlib
import json
import sys
import types

import httpx
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from tests.test_request_agent import POLICIES, TODAY, chain_of, req, wx


def _run_with_events(**kw):
    events = []
    r = req(f"Heavy rain hit Nagpur on {TODAY}. Which insured farms qualify for a payout?", on_event=events.append, **kw)
    return r, events


def test_every_node_and_step_is_streamed_in_order():
    r, ev = _run_with_events()
    starts = [e["node"] for e in ev if e["type"] == "node" and e["phase"] == "start"]
    assert starts[:-1] == r["route"] and starts[-1] == "human_gate"   # paused before the route is saved
    steps = [e["step"] for e in ev if e["type"] == "step"]
    assert [s["n"] for s in steps] == [s["n"] for s in r["trace"]]
    assert ev[0] == {"type": "run", "run_id": r["id"], "phase": "start"}
    # the human gate pauses the run; the stream says so
    assert any(e["type"] == "node" and e["node"] == "human_gate" and e["phase"] == "paused" for e in ev)


def test_stream_carries_what_the_map_needs():
    r, ev = _run_with_events()
    ends = {e["node"]: e for e in ev if e["type"] == "node" and e["phase"] == "end"}
    assert ends["storm"]["data"]["affected_farm_ids"] == r["event"]["affected_farm_ids"]
    assert {p["farm_id"] for p in ends["claims"]["data"]["proposals"]} == {x["farm_id"] for x in r["recommendations"]}
    assert ends["compliance"]["data"]["compliance"]["needs_human"] == r["compliance"]["needs_human"]
    assert ends["weather"]["data"]["weather"]["peak_mm_hr"] == r["weather"]["peak_mm_hr"]
    assert all(isinstance(e["ms"], int) for e in ends.values())


def test_retries_and_reroutes_are_visible_live():
    def down():
        raise httpx.ConnectError("offline")
    r, ev = _run_with_events(weather=chain_of(("open_meteo", down), ("imd_district_rainfall", lambda: wx(30.0, "imd"))))
    kinds = [e["step"]["kind"] for e in ev if e["type"] == "step"]
    assert "retry" in kinds and "reroute" in kinds and r["weather"]["source"] == "imd"


def test_a_broken_watcher_never_breaks_the_run():
    def boom(_):
        raise RuntimeError("browser went away")
    r = req(f"Heavy rain hit Nagpur on {TODAY}. Which insured farms qualify for a payout?", on_event=boom)
    plain = req(f"Heavy rain hit Nagpur on {TODAY}. Which insured farms qualify for a payout?")
    assert r["status"] == plain["status"] == "awaiting_human"
    assert r["compliance"]["total_amount"] == plain["compliance"]["total_amount"]


# ── API ─────────────────────────────────────────────────────────────────────

class FakeFS:
    def __init__(self):
        self.runs = {}

    def list_all_policies(self):
        return []

    def save_agent_run(self, run):
        self.runs[run["id"]] = run

    def get_policy_by_id(self, pid):
        return POLICIES.get(pid)

    def list_claims_by_policy(self, pid):
        return []

    def get_claim(self, cid):
        return None

    def create_claim_once(self, key, data):
        raise AssertionError("streaming must never create a claim")


@pytest.fixture
def api(monkeypatch):
    fake = FakeFS()
    mod = types.ModuleType("app.services.firestore_service")
    mod.firestore_service = fake
    monkeypatch.setitem(sys.modules, "app.services.firestore_service", mod)
    for m in ("app.api.agents", "app.api.command", "app.api.claims"):
        monkeypatch.delitem(sys.modules, m, raising=False)
    from app.services.agents import llm
    monkeypatch.setattr(llm, "chat_json", lambda *a, **k: None)
    agents = importlib.import_module("app.api.agents")
    from tests.test_command_centre import make_farms
    farms = make_farms(8)
    real = agents.run_request
    monkeypatch.setattr(agents, "run_request", lambda text, **kw: real(
        text, farms=farms, narrate=lambda r, f: None, chat=lambda s, u: None,
        weather=chain_of(("open_meteo", lambda: wx())), **kw))
    from app.core import firebase_auth
    app = FastAPI()
    app.include_router(agents.router)
    who = {"role": "insurer"}
    app.dependency_overrides[firebase_auth.get_current_user] = lambda: types.SimpleNamespace(
        uid="u1", id="u1", role=who["role"], email="u@x")
    client = TestClient(app)
    yield types.SimpleNamespace(fs=fake, as_role=lambda r: (who.update(role=r), client)[1])


def _events(resp):
    return [json.loads(line[6:]) for line in resp.text.splitlines() if line.startswith("data: ")]


def test_stream_endpoint_sends_steps_then_the_saved_record(api):
    resp = api.as_role("insurer").post("/api/agents/request/stream",
                                       json={"text": f"Heavy rain hit Nagpur on {TODAY}. Which farms qualify?"})
    assert resp.status_code == 200 and resp.headers["content-type"].startswith("text/event-stream")
    ev = _events(resp)
    assert ev[-1]["type"] == "result" and any(e["type"] == "step" for e in ev[:-1])
    run = ev[-1]["run"]
    assert run["status"] == "awaiting_human" and run["id"] in api.fs.runs
    assert run["actions"][0]["tool"] == "send_to_review" and run["actions"][0]["kind"] == "write"


def test_stream_handles_site_actions_and_roles(api):
    ev = _events(api.as_role("insurer").post("/api/agents/request/stream", json={"text": "show claims on hold"}))
    assert len(ev) == 1 and ev[0]["run"]["actions"][0]["path"] == "/insurer/claims?status=ON_HOLD"
    for role in ("farmer", "auditor"):
        assert api.as_role(role).post("/api/agents/request/stream", json={"text": "hello there"}).status_code == 403
