"""Chat site actions: the chatbot opens pages, filters, searches and prefills forms, and proposes state changes
that only run after a person confirms them. It never approves, rejects or pays."""
import importlib
import sys
import types

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.services.agents import site_actions as sa

CLAIMS = {
    "CLM-000123": {"id": "CLM-000123", "status": "AWAITING_APPROVAL", "recommended_amount": 12000, "history": [],
                   "approvals": [{"by": "someone", "at": "x"}]},
    "CLM-000777": {"id": "CLM-000777", "status": "ON_HOLD", "recommended_amount": 9000, "history": []},
    "CLM-000999": {"id": "CLM-000999", "status": "PAID", "recommended_amount": 5000, "history": []},
    "CLM-000555": {"id": "CLM-000555", "status": "DISPUTED", "recommended_amount": 5000, "history": []},
}


def _plan(text, role="insurer", chat=None):
    return sa.plan(text, role, get_claim=CLAIMS.get if role in sa.STAFF else None, chat=chat)


def _only(p):
    assert p is not None and len(p.actions) == 1
    return p.actions[0]


# ── planning ────────────────────────────────────────────────────────────────

@pytest.mark.parametrize("text,role,tool,path", [
    ("open claim CLM-000123", "insurer", "open_claim", "/insurer/claims?claim=CLM-000123"),
    ("open claim CLM-000123", "farmer", "open_claim", "/farmer/claims/CLM-000123"),
    ("show claims on hold", "insurer", "filter_claims", "/insurer/claims?status=ON_HOLD"),
    ("show claims awaiting approval", "auditor", "filter_claims", "/insurer/claims?status=AWAITING_APPROVAL"),
    ("show my rejected claims", "farmer", "filter_claims", "/farmer/claims?status=REJECTED"),
    ("list farmers in Nagpur", "insurer", "search_farmers", "/insurer/farmers?q=Nagpur"),
    ("find farmer Ramesh Patil", "auditor", "search_farmers", "/insurer/farmers?q=Ramesh%20Patil"),
    ("take me to the command centre", "insurer", "navigate", "/insurer/command"),
    ("go to dashboard", "auditor", "navigate", "/auditor"),
    ("open my bank details", "farmer", "navigate", "/farmer/bank"),
    ("create a new policy for farm F12", "insurer", "new_policy", "/insurer/policies/new?farmId=F12"),
    ("register a new farm", "farmer", "register_farm", "/farmer/farms/new"),
])
def test_read_actions_navigate_without_confirm(text, role, tool, path):
    a = _only(_plan(text, role))
    assert (a["tool"], a["path"], a["kind"], a["auto"]) == (tool, path, "read", True)


@pytest.mark.parametrize("text", [
    "Heavy rain hit Nagpur on 13 Sep 2026. Which farms qualify?",
    "show me which farms qualify after heavy rain in Nagpur on 13 Sep 2026",
    "What happens when rainfall crosses Strike 2 under RWBCIS?",
    "show me the policy limit under PMFBY",
    "why was claim CLM-000777 put on hold?",
    "explain claim CLM-000123",
])
def test_questions_and_investigations_go_to_the_request_agent(text):
    assert _plan(text) is None


def test_hold_is_a_write_that_needs_confirm_and_keeps_the_reason():
    p = _plan("put claim CLM-000123 on hold because the rain gauge looks faulty")
    a = _only(p)
    assert a["kind"] == "write" and a["auto"] is False and "path" not in a
    assert a["args"] == {"claim_id": "CLM-000123", "reason": "the rain gauge looks faulty"}
    assert "No money moves" in a["confirm"] and "12,000" in a["confirm"]


def test_requeue_needs_confirm_and_says_approval_is_still_needed():
    a = _only(_plan("send claim CLM-000777 back to review"))
    assert a["tool"] == "requeue_claim" and a["kind"] == "write"
    assert "fresh approval" in a["confirm"]


@pytest.mark.parametrize("verb", ["approve", "pay", "reject", "release payment for", "disburse"])
def test_money_and_final_decisions_are_refused_with_a_link(verb):
    p = _plan(f"{verb} claim CLM-000123")
    assert p.refusal and "can't approve" in p.refusal
    assert [a["tool"] for a in p.actions] == ["open_claim"] and p.actions[0]["auto"] is False
    assert all(a["kind"] == "read" for a in p.actions)


@pytest.mark.parametrize("role", ["farmer", "auditor"])
def test_only_staff_can_propose_writes(role):
    p = _plan("put claim CLM-000123 on hold", role)
    assert p.refusal and not p.actions


def test_role_guards_on_pages():
    assert _plan("open the command centre", "farmer").refusal
    assert _plan("show all farmers", "farmer").refusal
    assert _plan("open admin", "insurer").refusal
    assert _only(_plan("open admin", "admin"))["path"] == "/admin"


@pytest.mark.parametrize("text,msg", [
    ("hold claim CLM-000999", "paid"),
    ("put claim CLM-000555 on hold", "dispute"),
    ("put claim CLM-404404 on hold", "can't find"),
    ("send claim CLM-000999 back to review", "paid"),
])
def test_writes_check_the_claim_state_first(text, msg):
    p = _plan(text)
    assert not p.actions and msg in p.reply


def test_llm_pick_is_validated_against_the_registry():
    ok = lambda s, u: {"tool": "filter_claims", "args": {"status": "on_hold"}}
    assert _only(_plan("list that stuff for me", chat=ok))["path"].endswith("status=ON_HOLD")
    # an id the user never typed is rejected
    bad_id = lambda s, u: {"tool": "open_claim", "args": {"claim_id": "CLM-999999"}}
    assert _plan("pull up that big claim for me", chat=bad_id) is None
    # unknown tool, forbidden tool and wrong role are rejected
    assert _plan("queue everything now", chat=lambda s, u: {"tool": "approve_claim", "args": {}}) is None
    assert _plan("queue everything now", chat=lambda s, u: {"tool": "send_to_review", "args": {"run_id": "r"}}) is None
    assert _plan("find the registry", "farmer", chat=lambda s, u: {"tool": "search_farmers", "args": {"query": "registry"}}) is None
    # a valid page key is accepted
    a = _only(_plan("jump over to replay land", chat=lambda s, u: {"tool": "navigate", "args": {"page": "replay"}}))
    assert a["path"] == "/insurer/replay"


def test_review_action_offers_the_human_gate_only_for_paused_runs():
    run = {"id": "run1", "status": "awaiting_human", "compliance": {"farms": [
        {"farm_id": "F1", "status": "ready_for_approval"}, {"farm_id": "F2", "status": "blocked"},
        {"farm_id": "F3", "status": "needs_investigation"}]}}
    a = sa.review_action(run, "insurer")
    assert a["kind"] == "write" and a["args"] == {"run_id": "run1", "farm_ids": ["F1", "F3"]}
    assert "still needs a person's approval" in a["confirm"]
    assert sa.review_action(run, "auditor") is None
    assert sa.review_action({**run, "status": "completed"}, "insurer") is None


# ── API ─────────────────────────────────────────────────────────────────────

class FakeFS:
    def __init__(self):
        self.claims = {k: dict(v) for k, v in CLAIMS.items()}
        self.runs = {}

    def get_claim(self, cid):
        return self.claims.get(cid)

    def update_claim(self, cid, data):
        self.claims[cid].update(data)
        return self.claims[cid]

    def list_all_policies(self):
        return []

    def save_agent_run(self, run):
        self.runs[run["id"]] = run

    def get_policy_by_id(self, pid):
        return None

    def list_claims_by_policy(self, pid):
        return []

    def create_claim_once(self, key, data):
        raise AssertionError("the chat must never create a claim by itself")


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
    from app.core import firebase_auth
    app = FastAPI()
    app.include_router(agents.router)
    who = {"role": "insurer"}
    app.dependency_overrides[firebase_auth.get_current_user] = lambda: types.SimpleNamespace(
        uid="u1", id="u1", role=who["role"], email="u@x")
    client = TestClient(app)
    yield types.SimpleNamespace(fs=fake, mod=agents, as_role=lambda r: (who.update(role=r), client)[1])


def test_ask_returns_site_actions(api):
    r = api.as_role("insurer").post("/api/agents/ask", json={"text": "show claims on hold"}).json()
    assert r["request"]["intent"] == "site_action" and r["actions"][0]["path"] == "/insurer/claims?status=ON_HOLD"
    r = api.as_role("insurer").post("/api/agents/ask", json={"text": "approve claim CLM-000123"}).json()
    assert r["status"] == "out_of_scope" and r["refusal"] and r["actions"][0]["kind"] == "read"


def test_ask_does_not_change_anything_before_confirm(api):
    r = api.as_role("insurer").post("/api/agents/ask", json={"text": "put claim CLM-000123 on hold"}).json()
    assert r["actions"][0]["kind"] == "write"
    assert api.fs.claims["CLM-000123"]["status"] == "AWAITING_APPROVAL"


def test_execute_hold_after_confirm_uses_the_claim_rules(api):
    c = api.as_role("insurer")
    body = {"tool": "hold_claim", "args": {"claim_id": "CLM-000123", "reason": "gauge looks faulty"}}
    assert c.post("/api/agents/actions/execute", json=body).status_code == 428
    r = c.post("/api/agents/actions/execute", json={**body, "confirmed": True})
    assert r.status_code == 200 and r.json()["ok"]
    claim = api.fs.claims["CLM-000123"]
    assert claim["status"] == "ON_HOLD" and claim["approvals"] == [] and claim["decided_by"] == "u1"
    assert claim["history"][-1]["reason"] == "gauge looks faulty"


def test_execute_requeue_goes_back_to_approval_not_approved(api):
    r = api.as_role("admin").post("/api/agents/actions/execute",
                                  json={"tool": "requeue_claim", "args": {"claim_id": "CLM-000777"}, "confirmed": True})
    assert r.status_code == 200 and api.fs.claims["CLM-000777"]["status"] == "AWAITING_APPROVAL"


@pytest.mark.parametrize("role", ["farmer", "auditor"])
def test_execute_refuses_other_roles(api, role):
    r = api.as_role(role).post("/api/agents/actions/execute",
                               json={"tool": "hold_claim", "args": {"claim_id": "CLM-000123"}, "confirmed": True})
    assert r.status_code == 403 and api.fs.claims["CLM-000123"]["status"] == "AWAITING_APPROVAL"


@pytest.mark.parametrize("tool", ["approve_claim", "pay_claim", "navigate", "open_claim"])
def test_execute_only_runs_known_write_tools(api, tool):
    r = api.as_role("admin").post("/api/agents/actions/execute",
                                  json={"tool": tool, "args": {"claim_id": "CLM-000123"}, "confirmed": True})
    assert r.status_code == 422


def test_execute_rechecks_claim_state(api):
    r = api.as_role("insurer").post("/api/agents/actions/execute",
                                    json={"tool": "hold_claim", "args": {"claim_id": "CLM-000999"}, "confirmed": True})
    assert r.status_code == 409 and api.fs.claims["CLM-000999"]["status"] == "PAID"


def test_execute_send_to_review_goes_through_the_human_gate(api, monkeypatch):
    seen = {}

    def fake_decide(run_id, approve, reject, reason, uid):
        seen.update(run_id=run_id, approve=approve, reject=reject, uid=uid)
        return {"queued": [{"claim_id": "c1", "status": "AWAITING_APPROVAL"}]}
    monkeypatch.setattr(api.mod, "_decide", fake_decide)
    r = api.as_role("insurer").post("/api/agents/actions/execute", json={
        "tool": "send_to_review", "args": {"run_id": "run1", "farm_ids": ["F1", "F3"]}, "confirmed": True}).json()
    assert seen == {"run_id": "run1", "approve": ["F1", "F3"], "reject": [], "uid": "u1"}
    assert "waiting for a reviewer" in r["message"] and r["path"].endswith("AWAITING_APPROVAL")


def test_paused_investigation_in_chat_offers_the_review_action(api, monkeypatch):
    monkeypatch.setattr(api.mod, "request", lambda body, user: {
        "id": "run9", "status": "awaiting_human",
        "compliance": {"farms": [{"farm_id": "F1", "status": "ready_for_approval"}]}})
    r = api.as_role("insurer").post("/api/agents/ask",
                                    json={"text": "Heavy rain hit Nagpur on 13 Sep 2026. Which farms qualify?"}).json()
    assert r["actions"][0]["tool"] == "send_to_review" and r["actions"][0]["args"]["farm_ids"] == ["F1"]
