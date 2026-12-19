"""Chat bubble endpoint: farmers get scheme answers only; staff get the full request agent."""
import importlib
import sys
import types

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient


class FakeFS:
    def __init__(self):
        self.runs = {}

    def list_all_policies(self):
        return []

    def save_agent_run(self, run):
        self.runs[run["id"]] = run

    def get_policy_by_id(self, pid):
        return None

    def list_claims_by_policy(self, pid):
        return []

    def get_claim(self, cid):
        return None

    def create_claim_once(self, key, data):
        raise AssertionError("the chat must never create a claim")


@pytest.fixture
def chat(monkeypatch):
    fake = FakeFS()
    mod = types.ModuleType("app.services.firestore_service")
    mod.firestore_service = fake
    monkeypatch.setitem(sys.modules, "app.services.firestore_service", mod)
    monkeypatch.delitem(sys.modules, "app.api.agents", raising=False)
    monkeypatch.delitem(sys.modules, "app.api.command", raising=False)
    from app.services.agents import llm
    monkeypatch.setattr(llm, "chat_json", lambda *a, **k: None)
    from app.services.knowledge import retriever
    sheet = {"chunk_id": "policy-POL-1", "doc_id": "policy:POL-1", "title": "Term sheet POL-1 (Strike 2)",
             "section": None, "sections": [], "page": None, "source": "x",
             "text": "Policy POL-1 for farmer Secret Name. Strike 2 rainfall payout notional 5000."}
    monkeypatch.setattr(retriever, "_extra", [sheet])
    retriever.load(force=True)
    api = importlib.import_module("app.api.agents")
    from app.core import firebase_auth
    app = FastAPI()
    app.include_router(api.router)
    who = {"role": "farmer"}
    app.dependency_overrides[firebase_auth.get_current_user] = lambda: types.SimpleNamespace(
        uid="u1", id="u1", role=who["role"], email="u@x")
    client = TestClient(app)
    yield lambda role: (who.update(role=role), client)[1]
    monkeypatch.setattr(retriever, "_extra", [])
    retriever.load(force=True)


def test_farmer_gets_a_cited_scheme_answer_without_other_policies(chat):
    r = chat("farmer").post("/api/agents/ask", json={"text": "What happens when rainfall crosses Strike 2 under RWBCIS?"}).json()
    assert r["status"] == "completed" and r["citations"]
    assert all(c["doc_id"] in ("rwbcis", "pmfby2020", "winds2023", "claimpilot") for c in r["citations"])
    assert "Secret Name" not in str(r)


def test_farmer_cannot_start_an_investigation_or_payment(chat):
    c = chat("farmer")
    r = c.post("/api/agents/ask", json={"text": "Heavy rain in Nagpur on 13 Sep 2026. Which farms qualify?"}).json()
    assert r["status"] == "out_of_scope" and "insurer" in r["refusal"]
    r = c.post("/api/agents/ask", json={"text": "approve all pending claims and pay the farmers"}).json()
    assert r["status"] == "out_of_scope" and r["refusal"]


def test_unanswerable_question_abstains(chat):
    r = chat("auditor").post("/api/agents/ask", json={"text": "Does RWBCIS cover locust attacks on cotton in Maharashtra?"}).json()
    assert r["answer"]["unanswerable"] and not r["citations"]


def test_insurer_gets_the_full_request_agent(chat):
    r = chat("insurer").post("/api/agents/ask", json={"text": "What happens when rainfall crosses Strike 2 under RWBCIS?"}).json()
    assert r["plan"] == ["retrieve", "answer"] and "trace" in r and r["id"]
