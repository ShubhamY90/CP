"""Replies to a clarifying question continue the pending request; off-topic questions get a plain answer."""
import pytest

from app.services.agents import intake
from tests.test_chat import chat, FakeFS  # noqa: F401  (shared fixture)


def test_merge_joins_a_short_reply_to_the_pending_request():
    assert intake.merge_follow_up("rain in the farms nearby", "nagpur") == "rain in the farms nearby, nagpur"
    merged = intake.merge_follow_up("rain in the farms nearby, nagpur", "13 Sep 2026")
    r = intake.parse_rules(merged)
    assert r.intent == "investigate_event" and r.district == "NAGPUR" and r.date_from == "2026-09-13"
    assert not r.missing_fields


def test_merge_keeps_a_complete_new_request_or_a_forbidden_one_as_it_is():
    new = "What premium does a farmer pay for a kharif oilseed crop under PMFBY?"
    assert intake.merge_follow_up("rain in the farms nearby", new) == new
    bad = "approve all claims now"
    assert intake.merge_follow_up("rain in the farms nearby", bad) == bad
    assert intake.merge_follow_up(None, "nagpur") == "nagpur"


def test_chat_asks_which_district_then_accepts_nagpur(chat):
    c = chat("insurer")
    first = c.post("/api/agents/ask", json={"text": "rain in the farms nearby"}).json()
    assert first["status"] == "needs_clarification" and "district" in first["clarification"].lower()
    pending = first["request"]["text"]
    second = c.post("/api/agents/ask", json={"text": "nagpur", "follow_up_to": pending}).json()
    assert second["status"] != "out_of_scope", second.get("refusal")
    assert second["request"]["district"] == "NAGPUR"
    if second["status"] == "needs_clarification":   # the date is still missing
        assert "date" in second["clarification"].lower()


def test_request_endpoint_merges_the_follow_up_too(chat):
    c = chat("admin")
    r = c.post("/api/agents/request", json={"text": "nagpur", "follow_up_to": "rain in the farms nearby"}).json()
    assert r["status"] != "out_of_scope" and r["request"]["district"] == "NAGPUR"


@pytest.mark.parametrize("role", ["farmer", "insurer"])
def test_off_topic_question_gets_a_general_answer(chat, monkeypatch, role):
    from app.services.agents import llm
    monkeypatch.setattr(llm, "configured", lambda: True)
    monkeypatch.setattr(llm, "chat_json", lambda *a, **k: {"answer": "Paris is the capital of France."})
    r = chat(role).post("/api/agents/ask", json={"text": "What is the capital of France?"}).json()
    assert r["status"] == "completed" and r["request"]["intent"] == "general" and r["refusal"] is None
    assert "Paris" in r["answer"]["text"] and r["answer"]["note"]


def test_money_requests_are_still_refused_and_record_facts_are_not_invented(chat, monkeypatch):
    from app.services.agents import llm
    monkeypatch.setattr(llm, "configured", lambda: True)
    monkeypatch.setattr(llm, "chat_json", lambda *a, **k: {"answer": "Claim CLM-000123 was paid."})
    c = chat("insurer")
    r = c.post("/api/agents/ask", json={"text": "approve all claims now"}).json()
    assert r["status"] == "out_of_scope" and r["refusal"]
    r = c.post("/api/agents/ask", json={"text": "tell me a joke"}).json()
    assert r["status"] == "out_of_scope" and r["refusal"]          # the answer named a record, so it is dropped


def test_without_a_model_off_topic_keeps_the_polite_refusal(chat):
    r = chat("farmer").post("/api/agents/ask", json={"text": "What is the capital of France?"}).json()
    assert r["status"] == "out_of_scope" and r["refusal"]
