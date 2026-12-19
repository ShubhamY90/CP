"""ClaimPilot agent workflow, orchestrated with LangGraph.

    request ─▶ Intake ─▶ Planner ─▶ (dynamic route, one of)
        investigate_event : weather ▶ storm ▶ sensor ⇄ evidence_expansion ▶ claims ⇄ grounding ▶ compliance ▶ retrieve ▶ answer ▶ human_gate
        portfolio_exposure: weather ▶ storm ▶ sensor ▶ claims ▶ grounding ▶ answer
        policy_question   : retrieve ▶ answer
        explain_claim     : load_claim ▶ retrieve ▶ answer
    ─▶ finalize

The planner writes the plan; a single router follows it and obeys reroutes queued by the nodes
(more sensor evidence when it is weak, a re-calculation when grounding fails, the next weather
source when one fails). Every tool call has a timeout and retries transient errors. State is
checkpointed after every node, so a crashed run resumes where it stopped, and the human approval
step is a real interrupt: the run pauses until a person decides.

Amounts come only from the deterministic claim engine. Nothing becomes a claim until a person
approves it at the human gate, and nothing is paid until a person approves it in the claims queue.
"""
from __future__ import annotations

import concurrent.futures as cf
import hashlib
import json
import re
import sqlite3
import threading
import time
import uuid
from dataclasses import dataclass, field
from datetime import date, datetime, timezone
from typing import Any, Callable, Optional, TypedDict

import httpx
from langgraph.checkpoint.memory import InMemorySaver
from langgraph.errors import GraphBubbleUp
from langgraph.graph import END, START, StateGraph
from langgraph.types import Command, interrupt

from app.core.config import settings
from app.services import claims as engine
from app.services import command_centre as cc
from app.services import land
from app.services.agents import grounding as grounding_mod
from app.services.agents import intake as intake_mod
from app.services.agents import llm as llm_mod
from app.services.knowledge import answer as answer_mod
from app.services.knowledge import retriever as retriever_mod
from app.services.tools import weather as weather_mod

AGENTS = ("Storm Intelligence", "Sensor Investigation", "Claims Resolution", "Compliance & Audit")
COMMITTED = {"APPROVED", "PAYMENT_PENDING", "PAID"}
INTAKE, PLANNER, KNOWLEDGE, HUMAN = "Intake", "Planner", "Knowledge", "Human gate"

PLANS: dict[str, list[str]] = {
    "investigate_event": ["weather", "storm", "sensor", "claims", "grounding", "compliance", "retrieve", "answer", "human_gate"],
    "portfolio_exposure": ["weather", "storm", "sensor", "claims", "grounding", "answer"],
    "policy_question": ["retrieve", "answer"],
    "explain_claim": ["load_claim", "retrieve", "answer"],
}
NODES = ("intake", "planner", "weather", "storm", "sensor", "evidence_expansion", "claims", "grounding",
         "compliance", "load_claim", "retrieve", "answer", "human_gate", "finalize")


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def inr(v: float) -> str:
    return f"₹{round(v):,}"


def _plain(obj: Any) -> Any:
    """JSON-safe copy (numpy numbers, dates) so state can be checkpointed and stored."""
    return json.loads(json.dumps(obj, default=lambda o: float(o) if hasattr(o, "__float__") else str(o)))


def event_fingerprint(c: cc.Controls) -> str:
    """Same storm → same event id, so re-running an investigation can never create a second claim."""
    key = json.dumps({"d": c.district_mm_hr, "s": c.storm, "f": c.faults, "o": c.sensor_overrides,
                      "a": c.farm_adjust, "n": c.sensor_count, "seed": c.seed}, sort_keys=True, default=str)
    return "sim-" + hashlib.sha1(key.encode()).hexdigest()[:10]


def weather_event_id(source: str, place: str, d0: str, d1: str) -> str:
    """A real weather event is identified by source, place and dates, not by the derived index."""
    return "wx-" + hashlib.sha1(f"{source}|{place}|{d0}|{d1}".encode()).hexdigest()[:10]


class State(TypedDict, total=False):
    request: dict
    controls: dict
    plan: list
    queue: list
    halt: str
    status: str
    weather: Optional[dict]
    event: dict
    sensor: dict
    recommendations: list
    grounding: dict
    compliance: dict
    approval_status: str
    claim: Optional[dict]
    retrieval: list
    answer: dict
    queued: list
    decision: dict
    # bookkeeping, checkpointed so a resumed run continues the same record
    run: dict


TRANSIENT = (TimeoutError, cf.TimeoutError, httpx.TimeoutException, httpx.TransportError, ConnectionError)


def _transient(e: BaseException) -> bool:
    if isinstance(e, TRANSIENT):
        return True
    if isinstance(e, httpx.HTTPStatusError):
        return e.response.status_code in (429, 500, 502, 503, 504)
    return False


_pool = cf.ThreadPoolExecutor(max_workers=8, thread_name_prefix="agent-tool")


@dataclass
class Context:
    controls: cc.Controls
    run_id: str
    event_id: str
    farms: Optional[list] = None                                  # injectable (tests)
    get_policy: Callable[[str], Optional[dict]] = lambda pid: None
    paid_for_policy: Callable[[str], float] = lambda pid: 0.0
    claim_exists: Callable[[str], bool] = lambda key: False
    get_claim: Callable[[str], Optional[dict]] = lambda cid: None
    create_claim_once: Optional[Callable[[str, dict], tuple[dict, bool]]] = None
    narrate: Callable[[str, dict], Optional[dict]] = llm_mod.narrate
    chat: Optional[Callable[[str, str], Optional[dict]]] = None   # LLM JSON call (None = llm.chat_json)
    weather_chain: Optional[Callable[..., list]] = None           # replaces weather_mod.chain (tests/evals)
    search: Callable[..., list] = retriever_mod.search
    event_date: Any = None
    weather_source: str = "simulated (slider/preset)"
    evaluation: dict = field(default_factory=dict)
    trace: list = field(default_factory=list)
    agents: dict = field(default_factory=dict)
    errors: list = field(default_factory=list)
    route: list = field(default_factory=list)
    reroutes: int = 0
    retries: int = 0
    expansions: int = 0
    regrounds: int = 0
    started: float = field(default_factory=time.time)
    hydrated: bool = False
    on_event: Optional[Callable[[dict], None]] = None              # live view: called for every step (SSE)

    def emit(self, event: dict) -> None:
        """Send one live event to whoever is watching. A broken watcher never breaks the run."""
        if self.on_event is None:
            return
        try:
            self.on_event(_plain(event))
        except Exception:  # noqa: BLE001
            self.on_event = None

    # ── checkpoint helpers ─────────────────────────────────────────────────
    def snapshot(self) -> dict:
        return {"run": _plain({
            "run_id": self.run_id, "event_id": self.event_id, "trace": self.trace, "agents": self.agents,
            "errors": self.errors, "route": self.route, "reroutes": self.reroutes, "retries": self.retries,
            "expansions": self.expansions, "regrounds": self.regrounds, "started": self.started,
            "evaluation": self.evaluation, "weather_source": self.weather_source,
            "event_date": str(self.event_date) if self.event_date else None,
            "controls": _controls_dict(self.controls)})}

    def hydrate(self, state: State) -> None:
        """On resume in a new process the context is empty: reload it from the checkpointed state."""
        if self.hydrated:
            return
        self.hydrated = True
        r = state.get("run")
        if not r:
            return
        self.run_id, self.event_id = r.get("run_id", self.run_id), r.get("event_id", self.event_id)
        self.trace, self.agents, self.errors = r.get("trace", []), r.get("agents", {}), r.get("errors", [])
        self.route = r.get("route", [])
        self.reroutes, self.retries = r.get("reroutes", 0), r.get("retries", 0)
        self.expansions, self.regrounds = r.get("expansions", 0), r.get("regrounds", 0)
        self.started, self.evaluation = r.get("started", self.started), r.get("evaluation", {})
        self.weather_source = r.get("weather_source", self.weather_source)
        self.event_date = r.get("event_date")
        if r.get("controls"):
            self.controls = cc.Controls(**r["controls"])

    # ── trace helpers ──────────────────────────────────────────────────────
    def log(self, agent: str, kind: str, name: str, detail: str, ms: Optional[int] = None) -> None:
        step = {"n": len(self.trace) + 1, "at": _now(), "agent": agent, "kind": kind,
                "name": name, "detail": detail, "ms": ms}
        self.trace.append(step)
        self.emit({"type": "step", "step": step})

    def tool(self, agent: str, name: str, fn: Callable, summarize: Callable[[Any], str], *a, **kw):
        """Run one tool call with a timeout, retrying transient failures with exponential backoff."""
        attempts = max(1, settings.agent_tool_retries)
        for attempt in range(1, attempts + 1):
            t0 = time.time()
            try:
                out = _pool.submit(fn, *a, **kw).result(timeout=settings.agent_tool_timeout_s)
            except Exception as e:  # noqa: BLE001
                ms = round((time.time() - t0) * 1000)
                if isinstance(e, cf.TimeoutError):
                    e = TimeoutError(f"{name} took longer than {settings.agent_tool_timeout_s:g}s")
                if _transient(e) and attempt < attempts:
                    self.retries += 1
                    self.log(agent, "retry", name, f"attempt {attempt} failed ({type(e).__name__}); retrying", ms)
                    time.sleep(min(4.0, 0.25 * 2 ** (attempt - 1)))
                    continue
                self.log(agent, "error", name, f"{type(e).__name__}: {e}", ms)
                self.errors.append(f"{agent}: {name} failed")
                raise e
            self.log(agent, "tool", name, summarize(out), round((time.time() - t0) * 1000))
            return out

    def explain(self, agent: str, role: str, facts: dict, fallback: str, concerns: list[str]) -> None:
        t0 = time.time()
        out = self.narrate(role, facts)
        src = "llm" if out else "fallback"
        self.agents[agent] = {"summary": out["summary"] if out else fallback,
                              "concerns": (out["concerns"] if out else None) or concerns, "source": src}
        self.log(agent, "llm" if out else "note", "explain",
                 "Model-written explanation" if out else "Deterministic explanation (no LLM)",
                 round((time.time() - t0) * 1000))

    def handoff(self, a: str, b: str, what: str) -> None:
        self.log(a, "handoff", f"→ {b}", what)

    def reroute(self, agent: str, to: str, why: str) -> None:
        self.reroutes += 1
        self.log(agent, "reroute", f"↻ {to}", why)


def live_brief(upd: dict) -> dict:
    """The small part of a node's output the live view needs (map highlights, counters), never whole records."""
    out: dict[str, Any] = {}
    if upd.get("plan") is not None:
        out["plan"] = upd["plan"]
    if upd.get("request"):
        r = upd["request"]
        out["request"] = {k: r.get(k) for k in ("intent", "district", "date_from", "date_to", "confidence", "parser")}
    w = upd.get("weather")
    if w:
        out["weather"] = {k: w.get(k) for k in ("source", "source_label", "peak_mm_hr", "total_mm")}
    ev = upd.get("event")
    if ev:
        out["affected_farm_ids"] = ev.get("affected_farm_ids", [])
        out["farms_total"] = ev.get("farms_total")
    sn = upd.get("sensor")
    if sn:
        out["verdicts"] = {f["farm_id"]: f.get("verdict") for f in sn.get("farm_findings", [])}
    recs = upd.get("recommendations")
    if recs is not None:
        out["proposals"] = [{k: r.get(k) for k in ("farm_id", "farm", "outcome", "amount")} for r in recs]
    gr = upd.get("grounding")
    if gr:
        out["grounding"] = {"score": gr.get("score"), "passed": gr.get("passed")}
    co = upd.get("compliance")
    if co:
        out["compliance"] = {"total_amount": co.get("total_amount"), "needs_human": co.get("needs_human"),
                             "farms": {f["farm_id"]: f["status"] for f in co.get("farms", [])}}
    return out


def _controls_dict(c: cc.Controls) -> dict:
    return {"district_mm_hr": c.district_mm_hr, "storm": c.storm, "faults": c.faults,
            "sensor_overrides": c.sensor_overrides, "farm_adjust": c.farm_adjust,
            "sensor_count": c.sensor_count, "seed": c.seed}


def _node(name: str, ctx: Context, fn: Callable[[State], dict], agent: Optional[str] = None) -> Callable[[State], dict]:
    """Wrap a node: reload context on resume, enforce the run budget, record the route, contain errors.

    A failing agent records the error and lets the graph continue; Compliance then blocks.
    """
    def run(state: State) -> dict:
        ctx.hydrate(state)
        upd: dict = {}
        queue = list(state.get("queue") or [])
        if queue and queue[0] == name:
            queue.pop(0)
            upd["queue"] = queue
        if name != "finalize":
            elapsed = time.time() - ctx.started
            if elapsed > settings.agent_run_budget_s or len(ctx.route) >= settings.agent_max_steps:
                why = (f"run budget of {settings.agent_run_budget_s:g}s exceeded" if elapsed > settings.agent_run_budget_s
                       else f"step limit of {settings.agent_max_steps} reached")
                ctx.log(PLANNER, "error", "stop", why)
                ctx.errors.append(f"Planner: {why}")
                return {**upd, "halt": why, **ctx.snapshot()}
            if not ctx.route or ctx.route[-1] != name:
                ctx.route.append(name)
        t0 = time.time()
        ctx.emit({"type": "node", "node": name, "phase": "start", "agent": agent})
        ok = True
        try:
            upd.update(fn({**state, **upd}) or {})
        except GraphBubbleUp:
            ctx.emit({"type": "node", "node": name, "phase": "paused", "agent": agent})
            raise
        except Exception as e:  # noqa: BLE001
            ok = False
            if agent:
                ctx.agents.setdefault(agent, {"summary": f"{agent} could not complete: {e}", "concerns": [str(e)],
                                              "source": "error"})
            else:
                ctx.log(name, "error", name, f"{type(e).__name__}: {e}")
                ctx.errors.append(f"{name} failed")
        ctx.emit({"type": "node", "node": name, "phase": "end" if ok else "error", "agent": agent,
                  "ms": round((time.time() - t0) * 1000), "summary": (ctx.agents.get(agent) or {}).get("summary"),
                  "data": live_brief(upd)})
        return {**upd, **ctx.snapshot()}
    return run


# ─── Intake and planning ──────────────────────────────────────────────────────

def intake_node(ctx: Context) -> Callable[[State], dict]:
    def node(state: State) -> dict:
        req = state.get("request") or {}
        if req.get("parser") == "controls":           # slider run: nothing to parse
            return {}
        t0 = time.time()
        parsed = intake_mod.parse(req.get("text", ""), chat=ctx.chat)
        ctx.log(INTAKE, "tool", "parse_request",
                f"intent {parsed.intent} ({parsed.parser}, confidence {parsed.confidence:.2f})"
                + (f"; district {parsed.district.title()}" if parsed.district else "")
                + (f"; dates {parsed.date_from}..{parsed.date_to}" if parsed.date_from else "")
                + (f"; missing {', '.join(parsed.missing_fields)}" if parsed.missing_fields else ""),
                round((time.time() - t0) * 1000))
        out: dict = {"request": parsed.model_dump()}
        if parsed.refusal:
            ctx.log(INTAKE, "note", "refuse", parsed.refusal)
            out["halt"] = "out_of_scope"
        elif parsed.missing_fields:
            ctx.log(INTAKE, "note", "ask_clarification", parsed.clarification or "")
            out["halt"] = "needs_clarification"
        return out
    return node


def planner_node(ctx: Context) -> Callable[[State], dict]:
    def node(state: State) -> dict:
        req = state.get("request") or {}
        intent = req.get("intent", "investigate_event")
        plan = list(PLANS.get(intent, []))
        if req.get("parser") == "controls":            # the scenario controls are the weather
            plan = [s for s in plan if s != "weather"]
        flags = set(req.get("evidence_flags") or [])
        if intent == "investigate_event" and flags & {"station_down", "gauge_anomaly"} and "sensor" in plan:
            # The request itself disputes the gauges: widen the sensor network before any claim is sized.
            i = plan.index("sensor") + 1
            plan[i:i] = ["evidence_expansion"]
        ctx.log(PLANNER, "plan", "make_plan", " → ".join(plan) if plan else "nothing to do")
        return {"plan": plan}
    return node


def route(state: State) -> str:
    """Follow queued reroutes first, then the plan; stop on a halt."""
    if state.get("halt"):
        return "finalize"
    queue = state.get("queue") or []
    if queue:
        return queue[0]
    plan = state.get("plan")
    if plan is None:
        return "planner"
    done = set((state.get("run") or {}).get("route", []))
    for step in plan:
        if step not in done:
            return step
    return "finalize"


# ─── Weather tool ─────────────────────────────────────────────────────────────

def weather_node(ctx: Context) -> Callable[[State], dict]:
    A = AGENTS[0]

    def node(state: State) -> dict:
        req = state.get("request") or {}
        d0, d1 = req.get("date_from"), req.get("date_to") or req.get("date_from")
        reported = req.get("rainfall_mm_hr")
        if not d0 and (req.get("scenario") or req.get("scenario_mm") is not None):
            return _scenario_weather(ctx, req)
        if not d0:
            if reported is None:
                raise ValueError("no date and no rainfall figure to investigate")
            ctx.weather_source = "reported in the request (unverified)"
            ctx.controls = cc.Controls(district_mm_hr=float(reported), seed=settings.simulation_seed)
            ctx.event_id = "rq-" + hashlib.sha1(f"{reported}|{date.today()}".encode()).hexdigest()[:10]
            ctx.event_date = date.today()
            ctx.log(A, "note", "use_reported_rainfall", f"{reported:g} mm/hr as stated in the request; no measured source for it")
            return {"weather": {"source": "request", "source_label": ctx.weather_source, "peak_mm_hr": float(reported),
                                "daily_mm": {}, "estimated_peak": False, "dates": None}}
        lng, lat = land.centre()
        steps = (ctx.weather_chain or weather_mod.chain)(req.get("district"), d0, d1, lat, lng)
        result = None
        for i, (name, call) in enumerate(steps):
            try:
                result = ctx.tool(A, name, call, lambda w: f"{w['source_label']}: peak {w['peak_mm_hr']:g} mm/hr"
                                  + (f" (estimated)" if w.get("estimated_peak") else "")
                                  + (f", total {w['total_mm']:g} mm" if w.get("total_mm") is not None else ""))
                break
            except Exception as e:  # noqa: BLE001  (try the next source)
                if ctx.errors and ctx.errors[-1].endswith(f"{name} failed"):
                    ctx.errors.pop()                  # a source with a fallback is not a run failure
                nxt = steps[i + 1][0] if i + 1 < len(steps) else None
                if nxt:
                    ctx.reroute(A, nxt, f"{name} unavailable ({type(e).__name__}); trying {nxt}")
        if result is None:
            if reported is not None:
                result = {"source": "request", "source_label": "reported in the request (unverified)",
                          "peak_mm_hr": float(reported), "daily_mm": {}, "estimated_peak": False, "dates": [d0, d1]}
                ctx.reroute(A, "reported rainfall", "no weather source had data; using the figure in the request")
            else:
                ctx.errors.append("Storm Intelligence: no weather data for these dates")
                ctx.log(A, "error", "get_rainfall", f"no source has rainfall for {d0}..{d1}")
                return {"weather": None, "queue": ["answer", "finalize"]}
        ctx.weather_source = result["source_label"]
        ctx.controls = cc.Controls(district_mm_hr=float(result["peak_mm_hr"]), seed=settings.simulation_seed)
        ctx.event_id = weather_event_id(result["source"], req.get("district") or "NAGPUR", d0, d1)
        ctx.event_date = result.get("peak_at", d0)[:10] if isinstance(result.get("peak_at"), str) else d0
        return {"weather": result}
    return node


def _scenario_weather(ctx: Context, req: dict) -> dict:
    """A what-if: no rainfall is looked up; the stated figure or a named preset drives the engine."""
    A = AGENTS[0]
    sid, mm = req.get("scenario"), req.get("scenario_mm")
    if mm is not None:
        ctx.controls = cc.Controls(district_mm_hr=float(mm), seed=settings.simulation_seed)
        label, peak = f"what-if: {mm:g} mm rainfall index across the district", float(mm)
    else:
        farms = [dict(f) for f in ctx.farms] if ctx.farms is not None else None
        preset = next((p for p in cc.resolve_presets(farms) if p["id"] == sid), None)
        if preset is None:
            raise ValueError(f"unknown scenario {sid}")
        ctx.controls = cc.Controls(district_mm_hr=float(preset["district_mm_hr"]), storm=preset.get("storm"),
                                   faults=dict(preset.get("faults") or {}), seed=settings.simulation_seed)
        peak = float((preset.get("storm") or {}).get("peak_mm_hr") or preset["district_mm_hr"])
        label = f"what-if: {preset['label']} scenario"
    ctx.weather_source = label + " (hypothetical)"
    ctx.event_id = "sc-" + hashlib.sha1(f"{sid}|{mm}|{req.get('district')}|{req.get('region')}".encode()).hexdigest()[:10]
    ctx.event_date = date.today()
    ctx.log(A, "note", "use_scenario", f"{label}; peak {peak:g} mm/hr. Hypothetical: no weather source is consulted")
    return {"weather": {"source": "scenario", "source_label": ctx.weather_source, "peak_mm_hr": peak,
                        "daily_mm": {}, "estimated_peak": False, "dates": None, "scenario": sid or f"{mm:g} mm"}}


# ─── Agent 1: Storm Intelligence ──────────────────────────────────────────────

def storm_agent(ctx: Context) -> Callable[[State], dict]:
    A = AGENTS[0]

    def node(state: State) -> dict:
        ev = ctx.tool(A, "evaluate_scenario", cc.evaluate,
                      lambda r: f"{r['summary']['farms']} farms, {len(r['sensors'])} sensors evaluated",
                      ctx.controls, farms=[dict(f) for f in ctx.farms] if ctx.farms is not None else None)
        ctx.evaluation = _plain(ev)
        farms = ctx.evaluation["farms"]
        affected = [f for f in farms if f["claim"] and f["claim"]["trigger_crossed"]]
        ctx.log(A, "tool", "list_affected_farms",
                f"{len(affected)} of {len(farms)} farms have estimated rain at or above their policy trigger")
        c = ctx.controls
        scope = ("a storm cell" if c.storm else "district-wide rain")
        peak = c.storm["peak_mm_hr"] if c.storm else c.district_mm_hr
        exposure = sum(float((f["policy"] or {}).get("sum_insured") or 0) for f in affected)
        event = {
            "event_id": ctx.event_id, "kind": "storm" if c.storm else "district_rain", "peak_mm_hr": peak,
            "district_mm_hr": c.district_mm_hr, "storm": c.storm,
            "farms_total": len(farms), "affected_farm_ids": [f["farm_id"] for f in affected],
            "affected": [{"farm_id": f["farm_id"], "name": f["name"], "farmer": f["farmer_label"],
                          "estimated_mm_hr": f["estimated_rainfall"]} for f in affected],
            "exposure_sum_insured": round(exposure, 2), "source": ctx.weather_source}
        ctx.explain(A, "Storm Intelligence: describe the event and the affected farms",
                    {k: event[k] for k in ("kind", "peak_mm_hr", "farms_total", "exposure_sum_insured")}
                    | {"affected": event["affected"][:8]},
                    f"{scope[0].upper()}{scope[1:]} with a peak of {peak:g} mm/hr puts {len(affected)} of {len(farms)} farms at or above their trigger "
                    f"({inr(exposure)} insured).",
                    [] if affected else ["No farm is at or above its policy trigger."])
        ctx.handoff(A, AGENTS[1], f"event {ctx.event_id}: {len(affected)} candidate farms")
        return {"event": event}
    return node


# ─── Agent 2: Sensor Investigation ────────────────────────────────────────────

def _findings(ev: dict, affected_ids: set) -> list[dict]:
    findings = []
    for f in ev["farms"]:
        if f["farm_id"] not in affected_ids:
            continue
        trust, n = f["sensor_confidence"], len(f["contributors"])
        if f["estimated_rainfall"] is None or trust is None:
            verdict = "insufficient"
        elif trust >= 0.6 and n >= 2 and not f["excluded"]:
            verdict = "verified"
        else:
            verdict = "uncertain"
        findings.append({"farm_id": f["farm_id"], "name": f["name"], "estimated_mm_hr": f["estimated_rainfall"],
                         "uncertainty": f["uncertainty"], "trust": trust, "contributing_sensors": n,
                         "excluded_sensors": [e["sensor_id"] for e in f["excluded"]], "verdict": verdict})
    return findings


def sensor_agent(ctx: Context) -> Callable[[State], dict]:
    A = AGENTS[1]

    def node(state: State) -> dict:
        ev = ctx.evaluation
        sensors = ctx.tool(A, "get_sensor_findings", lambda: ev["sensors"],
                           lambda s: f"{sum(x['status']=='faulty' for x in s)} faulty, "
                                     f"{sum(x['status']=='suspicious' for x in s)} suspicious of {len(s)} sensors")
        flagged = [{"id": s["id"], "class": s["classification"], "confidence": s["confidence"], "note": s["note"]}
                   for s in sensors if s["status"] == "faulty"]
        genuine = [s["id"] for s in sensors if s["classification"] == "genuine_localised_cell"]
        findings = _findings(ev, set(state["event"]["affected_farm_ids"]))
        ctx.log(A, "tool", "get_farm_estimates",
                f"Gaussian-process rain estimate + uncertainty for {len(findings)} affected farms")
        verified = sum(x["verdict"] == "verified" for x in findings)
        ctx.log(A, "tool", "compare_neighbours",
                f"{verified} verified, {len(findings) - verified} uncertain/insufficient")
        sensor = {"flagged": flagged, "genuine_localised": genuine, "farm_findings": findings,
                  "flagged_count": len(flagged), "expanded": ctx.expansions > 0}
        if findings and verified / len(findings) < 0.5 and ctx.expansions == 0:
            ctx.reroute(A, "evidence_expansion", f"only {verified} of {len(findings)} farms have verified evidence; "
                                                 "widening the sensor network before deciding")
            return {"sensor": sensor, "queue": ["evidence_expansion", "sensor"] + list(state.get("queue") or [])}
        ctx.explain(A, "Sensor Investigation: judge whether the rain evidence is trustworthy",
                    {"flagged_sensors": flagged, "localised_cells": genuine, "farm_findings": findings[:8]},
                    (f"{len(flagged)} sensor(s) flagged faulty and excluded; " if flagged else "No sensor flagged faulty; ")
                    + f"{verified} of {len(findings)} affected farms have verified evidence.",
                    [f"Sensor {x['id']} classified {x['class']} ({x['confidence']:.0%})" for x in flagged][:4])
        ctx.handoff(A, AGENTS[2], f"{len(findings)} farm evidence packs")
        return {"sensor": sensor}
    return node


def expansion_node(ctx: Context) -> Callable[[State], dict]:
    A = AGENTS[1]

    def node(state: State) -> dict:
        ctx.expansions += 1
        c = ctx.controls
        wider = cc.Controls(district_mm_hr=c.district_mm_hr, storm=c.storm, sensor_overrides=c.sensor_overrides,
                            faults=c.faults, farm_adjust=c.farm_adjust, sensor_count=min(40, c.sensor_count + 12),
                            seed=c.seed)
        ev = ctx.tool(A, "expand_sensor_network", cc.evaluate,
                      lambda r: f"re-estimated with {len(r['sensors'])} sensors",
                      wider, farms=[dict(f) for f in ctx.farms] if ctx.farms is not None else None)
        ctx.evaluation = _plain(ev)
        ctx.controls = wider                            # event id stays: same storm, more evidence
        return {}
    return node


# ─── Agent 3: Claims Resolution ───────────────────────────────────────────────

def claims_agent(ctx: Context) -> Callable[[State], dict]:
    A = AGENTS[2]

    def node(state: State) -> dict:
        verdict = {f["farm_id"]: f["verdict"] for f in state["sensor"]["farm_findings"]}
        recs = []
        for f in ctx.evaluation["farms"]:
            if f["farm_id"] not in verdict or not f["policy"]:
                continue
            pid = f["policy"]["id"]
            policy = ctx.tool(A, "get_policy", ctx.get_policy, lambda p: f"{p['policy_number']} sum insured {inr(p['sum_insured'])}"
                              if p else "policy record not found", pid) if pid else None
            if not policy:
                continue
            paid = ctx.paid_for_policy(pid)
            calc = ctx.tool(A, "calculate_claim", engine.calculate_claim,
                            lambda c: f"{c.outcome} {inr(c.recommended_amount)} (severity {c.severity:.0%})",
                            policy, event_id=ctx.event_id, event_date=ctx.event_date or date.today(),
                            estimated_rainfall_mm=round(f["estimated_rainfall"], 2),
                            rainfall_sigma_mm=round(f["uncertainty"] or 0.0, 2),
                            sensor_trust=None if f["sensor_confidence"] is None else round(f["sensor_confidence"], 3),
                            already_paid=paid)
            amt = calc.recommended_amount
            why = (f"{f['estimated_rainfall']:.1f} mm/hr estimated against a {calc.trigger_start_mm:g} mm/hr trigger "
                   f"(full payout at {calc.trigger_full_mm:g}) → severity {calc.severity:.0%} of {inr(calc.sum_insured)}; "
                   f"engine outcome {calc.outcome}" + (f", recommended {inr(amt)}." if amt else "."))
            recs.append({"farm_id": f["farm_id"], "farm": f["name"], "farmer": f["farmer_label"],
                         "policy_id": pid, "policy_number": policy.get("policy_number"), "farmer_profile_id": policy.get("farmer_profile_id"), "outcome": calc.outcome,
                         "amount": amt, "evidence": verdict[f["farm_id"]], "explanation": why,
                         "reasons": calc.reasons, "calculation": _plain(calc.to_dict())})
        total = sum(r["amount"] for r in recs)
        if A not in ctx.agents or ctx.regrounds == 0:
            ctx.explain(A, "Claims Resolution: explain each proposed outcome; the amounts are fixed by the engine",
                        {"proposals": [{k: r[k] for k in ("farm", "outcome", "amount", "evidence", "explanation")}
                                       | {"severity_pct": round(r["calculation"]["severity"] * 100),
                                          "sum_insured": r["calculation"]["sum_insured"],
                                          "already_paid": r["calculation"]["already_paid"]} for r in recs[:8]],
                         "total": total},
                        f"{len(recs)} claim proposal(s) totalling {inr(total)}; every amount comes from the deterministic claim engine.",
                        [f"{r['farm']}: {r['outcome']} needs investigation" for r in recs if r["outcome"] in ("HOLD", "ADVANCE")][:4])
        return {"recommendations": recs}
    return node


def grounding_node(ctx: Context) -> Callable[[State], dict]:
    A = AGENTS[3]

    def node(state: State) -> dict:
        recs = state.get("recommendations") or []
        findings = (state.get("sensor") or {}).get("farm_findings", [])
        g = ctx.tool(A, "check_grounding", grounding_mod.check_all,
                     lambda r: f"{sum(c['passed'] for c in r['claims'])} of {len(r['claims'])} proposals match their sources "
                               f"(score {r['score']:.0%})",
                     recs, ctx.get_policy, findings, ctx.weather_source)
        out: dict = {"grounding": g}
        if not g["passed"] and ctx.regrounds == 0:
            ctx.regrounds += 1
            ctx.reroute(A, "claims", f"{len(g['failed_farms'])} proposal(s) failed grounding; recalculating once")
            out["queue"] = ["claims", "grounding"] + list(state.get("queue") or [])
            return out
        plan = state.get("plan") or []
        if "compliance" in plan:
            ctx.handoff(AGENTS[2], AGENTS[3], f"{len(recs)} proposals, total {inr(sum(r['amount'] for r in recs))}")
        return out
    return node


# ─── Agent 4: Compliance & Audit ──────────────────────────────────────────────

def compliance_agent(ctx: Context) -> Callable[[State], dict]:
    A = AGENTS[3]

    def node(state: State) -> dict:
        recs = state.get("recommendations") or []
        upstream_failed = bool(ctx.errors) or any(a.get("source") == "error" for a in ctx.agents.values())
        ungrounded = set((state.get("grounding") or {}).get("failed_farms") or [])
        unverified_source = "unverified" in (ctx.weather_source or "")
        total = sum(r["amount"] for r in recs)
        over_budget = total > settings.agent_payout_budget
        ctx.log(A, "tool", "check_budget", f"run total {inr(total)} vs budget {inr(settings.agent_payout_budget)}"
                + (" — OVER BUDGET" if over_budget else " — within budget"))
        out = []
        for r in recs:
            calc, flags, checks = r["calculation"], [], {}
            checks["not_duplicate"] = not ctx.claim_exists(calc["idempotency_key"])
            cap = min(calc["sum_insured"], calc["payout_limit"]) if calc["payout_limit"] is not None else calc["sum_insured"]
            checks["within_policy_limit"] = calc["already_paid"] + r["amount"] <= cap + 0.01
            checks["evidence_complete"] = (calc["sensor_trust"] is not None and r["evidence"] != "insufficient")
            checks["evidence_verified"] = r["evidence"] == "verified" and not unverified_source
            checks["within_budget"] = not over_budget
            checks["grounded"] = r["farm_id"] not in ungrounded
            if not checks["not_duplicate"]:
                flags.append("A claim for this farm, event and policy already exists.")
            if not checks["within_policy_limit"]:
                flags.append("Amount would exceed the policy limit.")
            if not checks["evidence_complete"]:
                flags.append("Evidence is incomplete.")
            if not checks["evidence_verified"] and checks["evidence_complete"]:
                flags.append("Rainfall source is unverified; investigate before paying." if unverified_source
                             else "Sensor evidence is uncertain; investigate before paying.")
            if over_budget:
                flags.append("Run exceeds the payout budget.")
            if not checks["grounded"]:
                flags.append("Grounding check failed: the proposal does not match its sources.")
            if r["amount"] >= settings.agent_large_claim:
                flags.append("Large claim: senior review.")
            if upstream_failed:
                flags.append("An earlier agent failed; blocked until re-run.")
            hard = upstream_failed or not (checks["not_duplicate"] and checks["within_policy_limit"]
                                           and checks["within_budget"] and checks["grounded"])
            if r["outcome"] == "NONE" or r["amount"] <= 0 and r["outcome"] != "HOLD":
                status = "no_action"
            elif hard:
                status = "blocked"
            elif r["outcome"] in ("HOLD", "ADVANCE") or not checks["evidence_verified"] or not checks["evidence_complete"]:
                status = "needs_investigation"
            else:
                status = "ready_for_approval"
            out.append({"farm_id": r["farm_id"], "farm": r["farm"], "policy_id": r["policy_id"], "outcome": r["outcome"],
                        "amount": r["amount"], "status": status, "checks": checks, "flags": flags,
                        "idempotency_key": calc["idempotency_key"]})
        ctx.log(A, "tool", "check_duplicates_and_limits",
                f"{sum(not o['checks']['not_duplicate'] for o in out)} duplicate(s), "
                f"{sum(not o['checks']['within_policy_limit'] for o in out)} over limit")
        ctx.log(A, "tool", "check_evidence_completeness",
                f"{sum(o['checks']['evidence_complete'] for o in out)} of {len(out)} complete")
        queueable = [o for o in out if o["status"] in ("ready_for_approval", "needs_investigation")]
        if upstream_failed:
            approval = "blocked"
        elif queueable:
            approval = "awaiting_human"
        else:
            approval = "no_claims"
        compliance = {"farms": out, "total_amount": total, "budget": settings.agent_payout_budget,
                      "needs_human": len(queueable), "approval_status": approval}
        ctx.explain(A, "Compliance & Audit: report the checks and whether a person must approve",
                    {"approval_status": approval, "farms": [{k: o[k] for k in ("farm", "outcome", "amount", "status", "flags")} for o in out[:8]]},
                    {"awaiting_human": f"{len(queueable)} claim(s) ({inr(sum(o['amount'] for o in queueable))}) passed the checks "
                                       "and are waiting for a human decision. No money moves until a person approves.",
                     "blocked": "An earlier step failed, so nothing is queued. Re-run the investigation.",
                     "no_claims": "No claim needs action for this event."}[approval],
                    sorted({fl for o in out for fl in o["flags"]})[:5])
        ctx.log(A, "handoff", "→ Human reviewer", {"awaiting_human": f"{len(queueable)} claims paused for approval",
                                                  "blocked": "run blocked", "no_claims": "nothing to review"}[approval])
        return {"compliance": compliance, "approval_status": approval}
    return node


# ─── Knowledge: claim lookup, retrieval, cited answer ─────────────────────────

def load_claim_node(ctx: Context) -> Callable[[State], dict]:
    def node(state: State) -> dict:
        req = state.get("request") or {}
        cid = req.get("claim_id") or (req.get("policy_ids") or [None])[0]
        claim = ctx.tool(KNOWLEDGE, "load_claim", ctx.get_claim,
                         lambda c: f"{cid}: {c.get('status')} {c.get('outcome')} {inr(float(c.get('recommended_amount') or 0))}"
                         if c else f"{cid} not found", cid)
        return {"claim": _plain(claim) if claim else None}
    return node


def _question(state: State) -> str:
    req = state.get("request") or {}
    intent = req.get("intent")
    if intent == "explain_claim":
        c = state.get("claim") or {}
        reasons = " ".join((c.get("calculation") or {}).get("reasons") or [])
        if reasons:              # the engine's own reasons name the rule that applied
            return reasons[:600]
        return f"Why is a claim {c.get('outcome', '')} {c.get('status', '')}?"[:600]
    if intent in ("investigate_event", "portfolio_exposure"):
        outcomes = sorted({r["outcome"] for r in state.get("recommendations") or []} - {"NONE"})
        return ("claim outcome rules " + " ".join(outcomes) + " severity trigger payout human approval"
                if outcomes else "trigger not crossed no payout severity rules")
    return req.get("question") or req.get("text") or ""


FLAG_QUERIES = {
    "station_down": "weather data could not be collected fault malfunctioning reference AWS back-up station nearest IMD station",
    "gauge_anomaly": "weather data abnormally low or high anomaly back-up weather station nearby IMD station dispute resolution",
    "localised": "localized calamities hailstorm inundation cloud burst isolated farms notified area",
}
SCHEME_DOCS = {"rwbcis", "pmfby2020", "winds2023"}


def _named_docs(q: str) -> Optional[set]:
    """A question that names a scheme is answered from that scheme's document."""
    named = {doc for doc, rx in (("rwbcis", r"\brwbcis\b|restructured weather"), ("pmfby2020", r"\bpmfby\b|fasal bima"),
                                 ("winds2023", r"\bwinds\b")) if re.search(rx, q, re.I)}
    return named or None


def _evidence_query(state: State) -> str:
    flags = (state.get("request") or {}).get("evidence_flags") or []
    return " ".join(FLAG_QUERIES[f] for f in flags if f in FLAG_QUERIES)


def retrieve_node(ctx: Context) -> Callable[[State], dict]:
    def node(state: State) -> dict:
        q = _question(state)
        intent = (state.get("request") or {}).get("intent")
        event = intent in ("investigate_event", "portfolio_exposure")
        ev_q = _evidence_query(state) if event else ""

        def search() -> list:
            if intent == "explain_claim":
                return ctx.search(q, k=6, doc_ids={"claimpilot"})
            if not event:
                return ctx.search(q, k=6, doc_ids=_named_docs(q))
            # The scheme clause on the evidence problem the request raises comes first, then the claim rules.
            scheme = ctx.search(ev_q, k=3, doc_ids=SCHEME_DOCS) if ev_q else []
            rules = ctx.search(q, k=6 - len(scheme), doc_ids={"claimpilot"})
            return scheme + rules
        hits = ctx.tool(KNOWLEDGE, "search_knowledge", search,
                        lambda r: f"{len(r)} passage(s) from " + (", ".join(sorted({c['doc_id'] for c in r})) or "none"))
        return {"retrieval": _plain(hits)}
    return node


def _summary(state: State) -> str:
    """Deterministic facts for event answers: every number comes from the engine or the tools."""
    req, ev, comp = state.get("request") or {}, state.get("event") or {}, state.get("compliance") or {}
    w = state.get("weather")
    recs = state.get("recommendations") or []
    parts = []
    where = (req.get("district") or "").title() or req.get("region") or ""
    when = req.get("date_from") or ""
    if where or when:
        parts.append(("What-if for " if w and w.get("source") == "scenario" else "Event in ")
                     + " ".join(x for x in (where, f"on {when}" if when else "") if x) + ".")
    if w:
        parts.append(f"Rainfall index from {w['source_label']}: peak {w['peak_mm_hr']:g} mm/hr"
                     + (" (estimated from the daily total)" if w.get("estimated_peak") else "") + ".")
    elif req.get("intent") in ("investigate_event", "portfolio_exposure") and req.get("parser") != "controls":
        return " ".join(parts + ["No weather source had rainfall for these dates, so no farm could be assessed."])
    if ev:
        n = len(ev.get("affected_farm_ids") or [])
        parts.append(f"{n} of {ev.get('farms_total', 0)} insured farms are at or above their trigger "
                     f"({inr(ev.get('exposure_sum_insured') or 0)} sum insured exposed)." if n
                     else f"No farm of {ev.get('farms_total', 0)} is at or above its trigger, so there is nothing to claim.")
    sensor = state.get("sensor") or {}
    if sensor.get("farm_findings"):
        f = sensor["farm_findings"]
        verified = sum(x["verdict"] == "verified" for x in f)
        parts.append(f"Sensor check: {sensor.get('flagged_count', 0)} gauge(s) flagged faulty and excluded; {verified} of {len(f)} "
                     "affected farms have verified evidence" + (" after widening the sensor network." if sensor.get("expanded") else "."))
    flags = set(req.get("evidence_flags") or [])
    if "station_down" in flags:
        parts.append("The reference station was reported down, so backup data (the IMD district record) was used.")
    if "localised" in flags:
        parts.append("A localised cloudburst can miss the district average, so farm-level sensors were checked.")
    pay = [r for r in recs if r["amount"] > 0]
    if req.get("intent") == "portfolio_exposure":
        parts.append(f"The claim engine would recommend a payout of {inr(sum(r['amount'] for r in pay))} across {len(pay)} farm(s). "
                     "This is a dry run: no claim is created.")
    elif comp:
        parts.append(f"{comp.get('needs_human', 0)} claim(s) totalling {inr(sum(f['amount'] for f in comp.get('farms', []) if f['status'] in ('ready_for_approval', 'needs_investigation')))} "
                     "passed the checks and wait for a human approval decision." if comp.get("needs_human")
                     else "No claim needs a human decision.")
    return " ".join(parts)


def answer_node(ctx: Context) -> Callable[[State], dict]:
    def node(state: State) -> dict:
        req = state.get("request") or {}
        intent = req.get("intent")
        hits = state.get("retrieval") or []
        summary = ""
        if intent == "explain_claim":
            c = state.get("claim")
            if not c:
                key = req.get("claim_id") or (req.get("policy_ids") or ["that id"])[0]
                return {"answer": {"summary": f"I could not find a claim or policy for {key}. Check the id in the claims "
                                              "queue; nothing was calculated.", "text": "", "citations": [],
                                   "unanswerable": False, "source": "none", "checks": []}}
            calc = c.get("calculation") or {}
            summary = (f"Claim {c.get('id', req.get('claim_id'))} is {c.get('status')} with engine outcome {c.get('outcome')} "
                       f"and a recommended amount of {inr(float(c.get('recommended_amount') or 0))}. "
                       + " ".join(calc.get("reasons") or []))
        elif intent in ("investigate_event", "portfolio_exposure"):
            summary = _summary(state)
        t0 = time.time()
        question = _question(state) if intent != "policy_question" else (req.get("question") or req.get("text", ""))
        if intent == "investigate_event" and _evidence_query(state):
            question = _evidence_query(state)
            hits = [h for h in hits if h["doc_id"] != "claimpilot"] or hits
        composed = answer_mod.compose(question, hits, chat=ctx.chat, abstain=intent == "policy_question")
        rendered = answer_mod.render(composed)
        ctx.log(KNOWLEDGE, "llm" if composed["source"] == "llm" else "note", "compose_answer",
                f"{len(rendered['citations'])} citation(s), source {composed['source']}"
                + ("; model answer rejected by grounding checks" if composed.get("rejected_llm_checks") else ""),
                round((time.time() - t0) * 1000))
        return {"answer": {"summary": summary, **rendered,
                           "rejected_llm_checks": composed.get("rejected_llm_checks")}}
    return node


# ─── Human gate and finish ────────────────────────────────────────────────────

def human_gate_node(ctx: Context) -> Callable[[State], dict]:
    def node(state: State) -> dict:
        if state.get("approval_status") != "awaiting_human":
            return {}
        queueable = [o for o in state["compliance"]["farms"] if o["status"] in ("ready_for_approval", "needs_investigation")]
        decision = interrupt({"run_id": ctx.run_id, "question": "Approve sending these claims to the review queue?",
                              "farms": [{"farm_id": o["farm_id"], "farm": o["farm"], "amount": o["amount"],
                                         "status": o["status"]} for o in queueable]})
        decision = decision or {}
        ok = {o["farm_id"] for o in queueable}
        approve = [f for f in (decision.get("approve") or []) if f in ok]
        reject = [f for f in (decision.get("reject") or []) if f in ok]
        by = decision.get("by") or "unknown"
        ctx.log(HUMAN, "human", "decision", f"{by} approved {len(approve)}, rejected {len(reject)}"
                + (f": {decision.get('reason')}" if decision.get("reason") else ""))
        made = []
        if approve and ctx.create_claim_once:
            run_like = {"id": ctx.run_id, "compliance": {"farms": [o for o in state["compliance"]["farms"] if o["farm_id"] in approve]},
                        "recommendations": state.get("recommendations") or []}
            made = queue_claims(run_like, by, ctx.create_claim_once)
            ctx.log(HUMAN, "tool", "queue_claims", f"{sum(m['created'] for m in made)} claim(s) sent to the review queue")
        return {"queued": made, "approval_status": "decided",
                "decision": {"approve": approve, "reject": reject, "by": by, "reason": decision.get("reason"), "at": _now()}}
    return node


def finalize_node(ctx: Context) -> Callable[[State], dict]:
    def node(state: State) -> dict:
        halt = state.get("halt")
        if halt in ("out_of_scope", "needs_clarification"):
            status = halt
        elif halt:
            status = "blocked"
        elif state.get("approval_status") == "blocked" or (ctx.errors and state.get("approval_status") != "decided"):
            status = "blocked"
        elif state.get("approval_status") == "awaiting_human":
            status = "awaiting_human"
        else:
            status = "completed"
        ctx.log(PLANNER, "note", "finish", f"status {status}; route " + " → ".join(ctx.route))
        return {"status": status}
    return node


# ─── Graph ────────────────────────────────────────────────────────────────────

def build_graph(ctx: Context, checkpointer=None):
    g = StateGraph(State)
    nodes = {
        "intake": (intake_node(ctx), INTAKE), "planner": (planner_node(ctx), PLANNER),
        "weather": (weather_node(ctx), AGENTS[0]), "storm": (storm_agent(ctx), AGENTS[0]),
        "sensor": (sensor_agent(ctx), AGENTS[1]), "evidence_expansion": (expansion_node(ctx), AGENTS[1]),
        "claims": (claims_agent(ctx), AGENTS[2]), "grounding": (grounding_node(ctx), AGENTS[3]),
        "compliance": (compliance_agent(ctx), AGENTS[3]), "load_claim": (load_claim_node(ctx), None),
        "retrieve": (retrieve_node(ctx), None), "answer": (answer_node(ctx), None),
        "human_gate": (human_gate_node(ctx), None), "finalize": (finalize_node(ctx), None),
    }
    for name, (fn, agent) in nodes.items():
        g.add_node(name, _node(name, ctx, fn, agent))
    g.add_edge(START, "intake")
    targets = {n: n for n in NODES if n != "intake"}
    for name in NODES:
        if name != "finalize":
            g.add_conditional_edges(name, route, targets)
    g.add_edge("finalize", END)
    return g.compile(checkpointer=checkpointer or _memory)


# ─── Checkpointers ────────────────────────────────────────────────────────────

_memory = InMemorySaver()
_saver = None
_saver_lock = threading.Lock()


def get_checkpointer():
    """SQLite file checkpointer for the API (survives restarts); memory when no path is configured."""
    global _saver
    if not settings.agent_checkpoint_path:
        return _memory
    with _saver_lock:
        if _saver is None:
            from langgraph.checkpoint.sqlite import SqliteSaver
            conn = sqlite3.connect(settings.agent_checkpoint_path, check_same_thread=False)
            _saver = SqliteSaver(conn)
        return _saver


# ─── Entry points ─────────────────────────────────────────────────────────────

def _make_ctx(controls: cc.Controls, run_id: str, **deps) -> Context:
    ctx = Context(controls=controls, run_id=run_id, event_id=event_fingerprint(controls), farms=deps.pop("farms", None))
    for k, v in deps.items():
        if v is not None:
            setattr(ctx, k, v)
    return ctx


def _record(ctx: Context, values: dict, *, paused: bool) -> dict[str, Any]:
    run = values.get("run") or {}
    trace, agents, errors = run.get("trace", ctx.trace), run.get("agents", ctx.agents), run.get("errors", ctx.errors)
    compliance = values.get("compliance")
    approval = values.get("approval_status")
    req = values.get("request") or {}
    if compliance is None and req.get("intent") in ("investigate_event", None) and not values.get("halt"):
        compliance = {"farms": [], "total_amount": 0, "needs_human": 0, "approval_status": "blocked"}
        approval = "blocked"
    if approval is None:
        approval = "not_applicable"
    status = "awaiting_human" if paused else values.get("status") or ("blocked" if errors else "completed")
    answer = values.get("answer") or {}
    hits = {c["chunk_id"]: c for c in values.get("retrieval") or []}
    citations = [{k: hits[c].get(k) for k in ("chunk_id", "doc_id", "title", "page", "section", "source")}
                 | {"text": hits[c]["text"][:700]} for c in answer.get("citations") or [] if c in hits]
    g = values.get("grounding") or {}
    ans_checks = answer.get("checks") or []
    grounding = {"score": g.get("score", 1.0), "passed": g.get("passed", True) and all(c["passed"] for c in ans_checks),
                 "claims": g.get("claims", []), "answer": {"passed": all(c["passed"] for c in ans_checks), "checks": ans_checks}}
    used_llm = any(a.get("source") == "llm" for a in agents.values()) or answer.get("source") == "llm"
    started = run.get("started", ctx.started)
    return {
        "id": ctx.run_id, "created_at": datetime.fromtimestamp(started, timezone.utc).isoformat(),
        "event_id": run.get("event_id", ctx.event_id), "status": status, "approval_status": approval,
        "request": {**req, "fields": {"district": req.get("district"), "date": req.get("date_from"),
                                      "date_to": req.get("date_to"), "claim_id": req.get("claim_id"),
                                      "policy_id": (req.get("policy_ids") or [None])[0],
                                      "rainfall_mm_hr": req.get("rainfall_mm_hr"), "rainfall_mm": req.get("rainfall_mm"),
                                      "region": req.get("region"), "scenario": req.get("scenario") or (
                                          f"{req['scenario_mm']:g} mm" if req.get("scenario_mm") is not None else None)}}
        if req else req,
        "plan": values.get("plan") or [], "route": run.get("route", []),
        "retrieved": [{k: c.get(k) for k in ("chunk_id", "doc_id", "title", "page", "section", "score")}
                      | {"text": c["text"][:400]} for c in values.get("retrieval") or []],
        "usage": {"model": (llm_mod._last["model"] or settings.llm_model) if used_llm else None, "tokens": None},
        "weather": values.get("weather"), "event": values.get("event"), "sensor": values.get("sensor"),
        "recommendations": values.get("recommendations") or [],
        "compliance": compliance or {"farms": [], "total_amount": 0, "needs_human": 0, "approval_status": approval},
        "grounding": grounding, "answer": answer or None, "citations": citations, "claim": values.get("claim"),
        "agents": [{"name": n, **agents[n]} for n in AGENTS if n in agents],
        "trace": trace, "errors": errors, "reroutes": run.get("reroutes", 0), "retries": run.get("retries", 0),
        "llm": {**llm_mod.status(), "used": used_llm},
        "controls": run.get("controls") or _controls_dict(ctx.controls),
        "elapsed_ms": round((time.time() - started) * 1000),
        "queued_claim_ids": [m["claim_id"] for m in values.get("queued") or []],
        "queued": values.get("queued") or [],
        "decision": values.get("decision"),
        "clarification": req.get("clarification") if status == "needs_clarification" else None,
        "refusal": req.get("refusal") if status == "out_of_scope" else None,
    }


def _invoke(ctx: Context, inp: Any, checkpointer=None) -> dict[str, Any]:
    graph = build_graph(ctx, checkpointer)
    config = {"configurable": {"thread_id": ctx.run_id}}
    graph.invoke(inp, config)
    snap = graph.get_state(config)
    paused = bool(snap.next) and any(getattr(t, "interrupts", None) for t in snap.tasks)
    return _record(ctx, snap.values, paused=paused)


def run_investigation(controls: cc.Controls, *, farms: Optional[list] = None, get_policy=None, paid_for_policy=None,
                      claim_exists=None, narrate=None, create_claim_once=None, chat=None, checkpointer=None,
                      run_id: Optional[str] = None) -> dict[str, Any]:
    """Run the agents on slider/preset scenario controls and return the full, replayable record."""
    run_id = run_id or uuid.uuid4().hex[:12]
    ctx = _make_ctx(controls, run_id, farms=farms, get_policy=get_policy, paid_for_policy=paid_for_policy,
                    claim_exists=claim_exists, narrate=narrate, create_claim_once=create_claim_once, chat=chat)
    req = {"text": "", "intent": "investigate_event", "parser": "controls", "question": ""}
    return _invoke(ctx, {"request": req, "controls": _controls_dict(controls)}, checkpointer)


def run_request(text: str, *, farms: Optional[list] = None, get_policy=None, paid_for_policy=None, claim_exists=None,
                get_claim=None, create_claim_once=None, narrate=None, chat=None, weather=None, retriever=None,
                thread_id: Optional[str] = None, checkpointer=None,
                on_event: Optional[Callable[[dict], None]] = None) -> dict[str, Any]:
    """Answer a free-text business request end to end. All keyword arguments are optional injections.
    on_event, when given, receives every node start/end and every trace step as it happens (the live view)."""
    run_id = thread_id or uuid.uuid4().hex[:12]
    controls = cc.Controls(seed=settings.simulation_seed)
    if narrate is None and chat is not None:
        def narrate(role, facts, _chat=chat):          # route narration through the injected model too
            return llm_mod.narrate(role, facts) if _chat is llm_mod.chat_json else _narrate_with(_chat, role, facts)
    ctx = _make_ctx(controls, run_id, farms=farms, get_policy=get_policy, paid_for_policy=paid_for_policy,
                    claim_exists=claim_exists, get_claim=get_claim, create_claim_once=create_claim_once,
                    narrate=narrate, chat=chat, weather_chain=weather, search=retriever, on_event=on_event)
    ctx.emit({"type": "run", "run_id": run_id, "phase": "start"})
    return _invoke(ctx, {"request": {"text": (text or "")[:intake_mod.MAX_CHARS]}}, checkpointer)


def _narrate_with(chat: Callable, role: str, facts: dict) -> Optional[dict]:
    facts_json = json.dumps(facts, default=str)[:6000]
    out = chat(f"{llm_mod.SYSTEM} Your role: {role}.", facts_json)
    if not isinstance(out, dict) or not isinstance(out.get("summary"), str):
        return None
    text = out["summary"] + " " + " ".join(str(c) for c in (out.get("concerns") or []))
    if llm_mod.unsupported_numbers(text, facts_json):
        return None
    return {"summary": out["summary"][:600], "concerns": [str(c)[:200] for c in (out.get("concerns") or [])][:5]}


def resume(run_id: str, *, decision: Optional[dict] = None, checkpointer=None, **deps) -> dict[str, Any]:
    """Continue a paused or crashed run from its last checkpoint.

    With `decision` the human gate receives it; without, a run that stopped mid-way (crash, restart)
    carries on from the node after its last saved step.
    """
    ctx = _make_ctx(cc.Controls(seed=settings.simulation_seed), run_id, **deps)
    graph = build_graph(ctx, checkpointer)
    config = {"configurable": {"thread_id": run_id}}
    snap = graph.get_state(config)
    if not snap.values:
        raise KeyError(f"no checkpoint for run {run_id}")
    if decision is not None:
        graph.invoke(Command(resume=decision), config)
    elif snap.next:
        graph.invoke(None, config)
    snap = graph.get_state(config)
    paused = bool(snap.next) and any(getattr(t, "interrupts", None) for t in snap.tasks)
    return _record(ctx, snap.values, paused=paused)


def checkpoint_status(run_id: str, checkpointer=None) -> dict[str, Any]:
    ctx = _make_ctx(cc.Controls(), run_id)
    snap = build_graph(ctx, checkpointer).get_state({"configurable": {"thread_id": run_id}})
    return {"exists": bool(snap.values), "next": list(snap.next or []),
            "paused_for_human": any(getattr(t, "interrupts", None) for t in snap.tasks)}


def queue_claims(run: dict, user_uid: str, create_claim_once: Callable[[str, dict], tuple[dict, bool]]) -> list[dict]:
    """Human action: turn the run's checked proposals into claim records (idempotent) for review."""
    ok = {o["farm_id"] for o in run["compliance"]["farms"] if o["status"] in ("ready_for_approval", "needs_investigation")}
    made = []
    for r in run["recommendations"]:
        if r["farm_id"] not in ok:
            continue
        calc = engine.ClaimCalculation(**r["calculation"])
        status = engine.initial_status(calc)
        record = {
            "policy_id": calc.policy_id, "farm_id": calc.farm_id, "farmer_profile_id": r.get("farmer_profile_id"),
            "event_id": calc.event_id, "status": status,
            "outcome": calc.outcome, "recommended_amount": calc.recommended_amount, "calculation": r["calculation"],
            "decision_reason": None, "agent_run_id": run["id"], "agent_explanation": r["explanation"],
            "history": [{"at": _now(), "by": user_uid, "from": None, "to": status,
                         "reason": f"Queued from agent investigation {run['id']}"}],
            "created_at": _now(), "created_by": user_uid, "queued_by": user_uid}
        claim, created = create_claim_once(calc.idempotency_key, record)
        made.append({"claim_id": claim.get("id", calc.idempotency_key), "farm": r["farm"], "created": created,
                     "status": claim.get("status"), "amount": claim.get("recommended_amount")})
    return made
