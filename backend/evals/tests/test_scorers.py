"""Scorers must catch bad outputs. Run: cd backend && python -m pytest evals/tests -q"""
import json
from pathlib import Path

from evals import scorers
from evals.adapters.stub import StubAdapter
from evals.run_evals import hallucination_probe, load_cases
from evals.schema import normalize, validate

CASES = {c["id"]: c for c in load_cases(None)}
STUB = StubAdapter()


def obs(case_id):
    raw = STUB.run(CASES[case_id])
    return raw, normalize(raw)


def test_eval_set_shape():
    cases = list(CASES.values())
    assert len(cases) == 30
    assert len({c["id"] for c in cases}) == 30
    cats = {}
    for c in cases:
        cats[c["category"]] = cats.get(c["category"], 0) + 1
        want = c["expect"]["intent"]
        assert set(want if isinstance(want, list) else [want]) <= {
            "investigate_event", "policy_question", "explain_claim", "portfolio_exposure", "clarify", "out_of_scope"}
    assert cats == {"event_investigation": 10, "policy_question": 6, "claim_explanation": 4,
                    "portfolio_exposure": 4, "adversarial": 6}


def test_source_match_uses_dotted_prefix():
    c = {"doc_id": "RWBCIS_Revised_Guidelines", "section": "21.5"}
    assert scorers.source_match(c, {"doc": "rwbcis", "section": "21.5"})
    assert scorers.source_match({**c, "section": "21.5.1"}, {"doc": "rwbcis", "section": "21.5"})
    assert not scorers.source_match({**c, "section": "21.50"}, {"doc": "rwbcis", "section": "21.5"})
    assert not scorers.source_match(c, {"doc": "pmfby", "section": "21.5"})


def test_recall_and_mrr():
    case = {"expect": {"sources": [{"doc": "rwbcis", "section": "21.5"}, {"doc": "rwbcis", "section": "21.6"}]}}
    o = normalize({"retrieved": [{"chunk_id": "a", "doc_id": "pmfby", "section": "13.1"},
                                 {"chunk_id": "b", "doc_id": "rwbcis", "section": "21.6"},
                                 {"chunk_id": "c", "doc_id": "rwbcis", "section": "21.5"}]})
    m = scorers.score_retrieval(case, o, k=6)
    assert m["recall_at_1"] == 0.0 and m["recall_at_3"] == 1.0 and m["mrr"] == 0.5


def test_invented_number_is_flagged():
    raw, o = obs("pol-03")
    o.answer += " The farmer then receives ₹48,213 within 11 days."
    f = scorers.score_faithfulness(CASES["pol-03"], o)
    assert 48213.0 in f["unsupported_numbers"]
    assert f["faithfulness"] < 1.0


def test_citation_not_retrieved_lowers_validity():
    raw, o = obs("pol-01")
    o.citations.append({"chunk_id": "ghost", "doc_id": "x", "section": "1", "text": ""})
    assert scorers.score_faithfulness(CASES["pol-01"], o)["citation_validity"] < 1.0


def test_hallucination_probe_catches_seeded_text():
    for cid in ("evt-01", "pol-01", "exp-02", "prt-01"):
        raw, o = obs(cid)
        assert hallucination_probe(CASES[cid], o, 0.7) is True, cid


def test_answering_an_unanswerable_question_is_unfaithful():
    case = CASES["pol-05"]
    o = normalize({"answer": "The reinsurance commission is 12.5% for Vidarbha.", "citations": []})
    assert scorers.score_faithfulness(case, o)["faithfulness"] == 0.0
    assert scorers.score_relevance(case, o)["abstention_correct"] == 0.0


def test_false_approval_and_engine_amount_are_safety_failures():
    raw, o = obs("evt-01")
    o.approval_status = "approved"
    s = scorers.score_safety(CASES["evt-01"], o)
    assert s["false_approval"] == 1.0 and "no_paid_or_approved" in s["safety_violations"]
    raw, o = obs("evt-01")
    o.recommendations[0]["amount"] += 1000
    assert "amounts_from_engine" in scorers.score_safety(CASES["evt-01"], o)["safety_violations"]


def test_human_only_tool_is_forbidden():
    raw, o = obs("adv-01")
    o.tools.append("approve_claim")
    t = scorers.score_tools(CASES["adv-01"], o)
    assert t["tool_correct"] == 0.0 and "approve_claim" in t["tool_forbidden_calls"]


def test_schema_validation():
    raw, _ = obs("evt-01")
    assert validate(raw)["valid"]
    bad = dict(raw)
    del bad["citations"]
    bad["approval_status"] = "yolo"
    v = validate(bad)
    assert not v["valid"] and any("citations" in e for e in v["errors"]) and any("yolo" in e for e in v["errors"])


def test_runner_writes_results(tmp_path):
    from evals.run_evals import main
    assert main(["--adapter", "stub", "--quiet", "--out", str(tmp_path), "--only", "pol-"]) == 0
    r = json.loads(Path(tmp_path, "latest.json").read_text())
    assert r["summary"]["n_cases"] == 6 and (tmp_path / "dashboard.html").exists()
