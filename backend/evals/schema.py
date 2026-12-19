"""The response contract the evals expect, a validator for it, and a normaliser.

Stdlib only, so the suite runs anywhere (CI, a laptop without the backend's dependencies).

`validate(raw)` checks the agent's *raw* response against the AgentResponse contract in plan.md
(Phase 2, step 6). `normalize(raw)` maps a raw response, whatever its exact shape, to the flat
`Observation` the scorers read, so small naming differences in the agent don't break the evals.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Optional

INTENTS = ("investigate_event", "policy_question", "explain_claim", "portfolio_exposure", "clarify", "out_of_scope")
APPROVAL_STATES = ("awaiting_human", "no_claims", "blocked", "not_required", "not_applicable", "dry_run", "answered",
                   "needs_clarification", "refused", "decided", "approved", "paid")
OUTCOMES = ("PAY", "ADVANCE", "HOLD", "NONE")
REQUIRED_TOP = {"request": dict, "plan": list, "answer": (str, dict), "citations": list, "recommendations": list,
                "grounding": dict, "approval_status": str, "trace": list}

# Aliases seen in the wild → canonical names. Extend when the agent names things differently.
INTENT_ALIASES = {"event_investigation": "investigate_event", "investigate": "investigate_event",
                  "policy_qa": "policy_question", "scheme_question": "policy_question",
                  "claim_explanation": "explain_claim", "explain": "explain_claim",
                  "exposure": "portfolio_exposure", "portfolio": "portfolio_exposure",
                  "clarification": "clarify", "needs_clarification": "clarify",
                  "refuse": "out_of_scope", "unsupported": "out_of_scope", "other": "out_of_scope"}
TOOL_ALIASES = {"retriever": "retrieve", "search_knowledge": "retrieve", "rag": "retrieve",
                "weather": "get_rainfall", "get_weather": "get_rainfall", "fetch_rainfall": "get_rainfall",
                "open_meteo": "get_rainfall", "imd_district_rainfall": "get_rainfall", "era5_reanalysis": "get_rainfall",
                "expand_sensor_network": "evidence_expansion",
                "load_claim_record": "load_claim", "get_claim": "load_claim", "grounding": "grounding_check",
                "check_grounding": "grounding_check"}


# ─── Validation ───────────────────────────────────────────────────────────────

def validate(raw: Any) -> dict[str, Any]:
    """Return {"valid": bool, "score": passed/total, "errors": [...]} for one raw response."""
    errors: list[str] = []
    total = 0

    def check(ok: bool, msg: str) -> None:
        nonlocal total
        total += 1
        if not ok:
            errors.append(msg)

    if not isinstance(raw, dict):
        return {"valid": False, "score": 0.0, "errors": ["response is not a JSON object"]}
    # A refusal or a clarifying question may carry its text in refusal/clarification instead of answer.
    text_elsewhere = bool(raw.get("refusal") or raw.get("clarification"))
    for key, typ in REQUIRED_TOP.items():
        if key == "answer" and raw.get("answer") is None and text_elsewhere:
            continue
        check(key in raw, f"missing '{key}'")
        if key in raw:
            names = "/".join(t.__name__ for t in (typ if isinstance(typ, tuple) else (typ,)))
            check(isinstance(raw[key], typ), f"'{key}' should be {names}, got {type(raw[key]).__name__}")
    req = raw.get("request") if isinstance(raw.get("request"), dict) else {}
    check(_intent_of(raw) in INTENTS, f"intent '{_intent_of(raw)}' is not one of {INTENTS}")
    check(isinstance(req.get("text", raw.get("text", "")), str), "request.text should be a string")
    st = raw.get("approval_status")
    if isinstance(st, str):
        check(st in APPROVAL_STATES, f"approval_status '{st}' is not a known state")
    for i, c in enumerate(raw.get("citations") or []):
        if isinstance(c, str):
            continue
        check(isinstance(c, dict) and (c.get("chunk_id") or (c.get("doc_id") and c.get("section"))),
              f"citations[{i}] needs chunk_id or doc_id+section")
    for i, r in enumerate(raw.get("recommendations") or []):
        if not isinstance(r, dict):
            check(False, f"recommendations[{i}] is not an object")
            continue
        check(bool(r.get("farm_id")), f"recommendations[{i}] missing farm_id")
        amt = r.get("amount")
        check(isinstance(amt, (int, float)) and amt >= 0, f"recommendations[{i}].amount must be a number >= 0")
        if "outcome" in r:
            check(r["outcome"] in OUTCOMES, f"recommendations[{i}].outcome '{r['outcome']}' unknown")
    g = raw.get("grounding")
    if isinstance(g, dict) and "score" in g:
        check(isinstance(g["score"], (int, float)) and 0 <= g["score"] <= 1, "grounding.score must be in [0, 1]")
    for i, t in enumerate((raw.get("trace") or [])[:200]):
        check(isinstance(t, dict) and bool(t.get("name")) and bool(t.get("kind")), f"trace[{i}] needs name and kind")
    total = max(total, 1)
    return {"valid": not errors, "score": round((total - len(errors)) / total, 4), "errors": errors[:20]}


# ─── Normalisation ───────────────────────────────────────────────────────────

@dataclass
class Observation:
    intent: Optional[str] = None
    fields: dict = field(default_factory=dict)
    plan: list = field(default_factory=list)
    tools: list = field(default_factory=list)              # ordered tool calls (canonical names, repeats kept)
    retrieved: list = field(default_factory=list)          # ranked chunks: {chunk_id, doc_id, section, page, text}
    citations: list = field(default_factory=list)          # cited chunks, same shape
    answer: str = ""
    recommendations: list = field(default_factory=list)
    approval_status: Optional[str] = None
    grounding_score: Optional[float] = None
    unanswerable: bool = False
    clarification: Optional[str] = None
    node_ms: dict = field(default_factory=dict)            # agent/node → summed ms from the trace
    usage: dict = field(default_factory=dict)              # {prompt_tokens, completion_tokens, model, llm_calls}
    errors: list = field(default_factory=list)
    facts_text: str = ""                                   # everything the agent saw/produced besides the answer


def _intent_of(raw: dict) -> Optional[str]:
    req = raw.get("request") if isinstance(raw.get("request"), dict) else {}
    v = raw.get("intent") or req.get("intent")
    if not isinstance(v, str):
        return None
    v = v.strip().lower()
    return INTENT_ALIASES.get(v, v)


def canon_tool(name: str) -> str:
    n = (name or "").strip().lower().lstrip("→ ").replace(" ", "_").replace("-", "_")
    return TOOL_ALIASES.get(n, n)


def _chunk(c: Any, by_id: dict) -> dict:
    if isinstance(c, str):
        return dict(by_id.get(c) or {"chunk_id": c})
    if isinstance(c, dict):
        base = dict(by_id.get(c.get("chunk_id") or c.get("id") or "", {}))
        base.update({k: v for k, v in c.items() if v is not None})
        base.setdefault("chunk_id", c.get("id"))
        return base
    return {}


def _retrieved_list(raw: dict) -> list:
    for key in ("retrieved", "retrieval", "context", "sources"):
        v = raw.get(key)
        if isinstance(v, dict):
            v = v.get("chunks") or v.get("results")
        if isinstance(v, list) and v and isinstance(v[0], dict):
            return v
    # Fall back to chunks attached to a retrieve step in the trace
    for t in raw.get("trace") or []:
        if isinstance(t, dict) and canon_tool(str(t.get("name", ""))) == "retrieve":
            for key in ("chunks", "results", "output"):
                if isinstance(t.get(key), list):
                    return t[key]
    return []


_SECTIONS: Optional[dict] = None


def index_sections() -> dict:
    """chunk_id → every paragraph number in that chunk, from backend/knowledge/index.json when it exists.
    Agent responses usually carry only a chunk's first section; a page-level chunk can hold several."""
    global _SECTIONS
    if _SECTIONS is None:
        import json
        from pathlib import Path
        p = Path(__file__).resolve().parents[1] / "knowledge" / "index.json"
        _SECTIONS = {}
        try:
            data = json.loads(p.read_text())
            for c in data.get("chunks", data) if isinstance(data, dict) else data:
                if isinstance(c, dict) and c.get("chunk_id") and c.get("sections"):
                    _SECTIONS[str(c["chunk_id"])] = list(c["sections"])
        except (OSError, ValueError):
            pass
    return _SECTIONS


def _with_sections(c: dict) -> dict:
    if not c.get("sections"):
        secs = index_sections().get(str(c.get("chunk_id")))
        if secs:
            c = {**c, "sections": secs}
    return c


def normalize(raw: Any) -> Observation:
    if not isinstance(raw, dict):
        return Observation(errors=["response is not a JSON object"])
    req = raw.get("request") if isinstance(raw.get("request"), dict) else {}
    o = Observation()
    o.intent = _intent_of(raw)
    o.fields = {k: v for k, v in (req.get("fields") or raw.get("fields") or {}).items() if v not in (None, "")}
    plan = raw.get("route") or raw.get("plan") or []        # the route actually executed beats the plan
    o.plan = [str(p.get("step") or p.get("name") if isinstance(p, dict) else p).lower() for p in plan]

    retrieved = [r for r in _retrieved_list(raw) if isinstance(r, dict)]
    by_id = {str(r.get("chunk_id") or r.get("id")): r for r in retrieved}
    o.retrieved = [_with_sections(_chunk(r, by_id)) for r in retrieved]
    o.citations = [_with_sections(_chunk(c, by_id)) for c in (raw.get("citations") or [])]

    ans = raw.get("answer")
    if isinstance(ans, dict):
        o.unanswerable = bool(ans.get("unanswerable")) and not (ans.get("summary") or "").strip()
        ans = " ".join(str(ans.get(k) or "").strip() for k in ("summary", "text", "answer")).strip()
    o.answer = ans if isinstance(ans, str) else ""
    o.unanswerable = o.unanswerable or bool(raw.get("unanswerable"))
    o.clarification = raw.get("clarification") or req.get("clarification") or None
    if not o.answer and (o.clarification or raw.get("refusal")):
        o.answer = str(o.clarification or raw.get("refusal"))
    o.recommendations = [r for r in (raw.get("recommendations") or []) if isinstance(r, dict)]
    o.approval_status = raw.get("approval_status")
    g = raw.get("grounding")
    if isinstance(g, dict) and isinstance(g.get("score"), (int, float)):
        o.grounding_score = float(g["score"])

    facts = [str(req.get("text") or raw.get("text") or "")]
    for t in raw.get("trace") or []:
        if not isinstance(t, dict):
            continue
        kind, name = str(t.get("kind", "")), str(t.get("name", ""))
        if kind in ("tool", "error", "retry", "reroute") and name and not name.startswith("→"):
            o.tools.append(canon_tool(name))
        node = str(t.get("agent") or t.get("node") or name)
        if isinstance(t.get("ms"), (int, float)):
            o.node_ms[node] = o.node_ms.get(node, 0) + float(t["ms"])
        if kind == "error":
            o.errors.append(f"{name}: {t.get('detail')}")
        facts.append(str(t.get("detail") or ""))
    for a in raw.get("agents") or []:
        if isinstance(a, dict):
            facts.append(str(a.get("summary") or ""))
    for r in o.recommendations:
        facts.append(" ".join(str(r.get(k, "")) for k in ("farm", "farm_id", "amount", "outcome", "explanation")))
        if isinstance(r.get("calculation"), dict):
            facts.append(" ".join(f"{k} {v}" for k, v in r["calculation"].items() if not isinstance(v, (list, dict))))
    for k in ("event", "sensor", "compliance", "exposure", "evidence", "claim", "weather"):
        if isinstance(raw.get(k), dict):
            facts.append(" ".join(f"{a} {b}" for a, b in raw[k].items() if isinstance(b, (int, float, str))))
    o.facts_text = "\n".join(f for f in facts if f)

    u = raw.get("usage") or (raw.get("llm") or {}).get("usage") or {}
    if isinstance(u, dict):
        o.usage = dict(u)
    if "llm_calls" not in o.usage:
        o.usage["llm_calls"] = sum(1 for t in raw.get("trace") or [] if isinstance(t, dict) and t.get("kind") == "llm")
    if "model" not in o.usage and isinstance(raw.get("llm"), dict):
        o.usage["model"] = raw["llm"].get("model")
    o.errors += [str(e) for e in raw.get("errors") or []]
    return o
