"""Run the eval set against an agent and write metrics.

    cd backend
    python -m evals.run_evals                      # auto: real agent if found (offline LLM), else stub
    python -m evals.run_evals --adapter stub       # reference stub, no backend deps
    python -m evals.run_evals --adapter inprocess --live          # real agent with the real LLM
    python -m evals.run_evals --adapter http       # running server (EVAL_API_URL, EVAL_API_TOKEN)
    python -m evals.run_evals --only pol- --judge  # subset by id prefix, plus LLM-as-judge
    python -m evals.run_evals --enforce            # exit 1 if a run gate in thresholds.json is missed

Writes results/<timestamp>.json, results/latest.json and results/dashboard.html.
"""
from __future__ import annotations

import argparse
import json
import sys
import time
import traceback
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

if __package__ in (None, ""):          # allow `python evals/run_evals.py` from backend/
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from evals import adapters, scorers  # noqa: E402
from evals.schema import Observation, normalize  # noqa: E402

HERE = Path(__file__).resolve().parent
CASES = HERE / "requests.jsonl"
RESULTS = HERE / "results"

INVENTED = " The insurer will also pay a goodwill bonus of ₹73,519 to every farmer within 9 days under clause 44.9."


def load_cases(only: list[str] | None) -> list[dict]:
    cases = [json.loads(line) for line in CASES.read_text(encoding="utf-8").splitlines() if line.strip()]
    if only:
        cases = [c for c in cases if any(c["id"].startswith(p) or c["category"] == p for p in only)]
    return cases


def score_case(case: dict, raw: Any, o: Observation, cfg: dict, k: int) -> dict:
    m: dict[str, Any] = {}
    m.update(scorers.score_intent(case, o))
    m.update(scorers.score_fields(case, o))
    m.update(scorers.score_route(case, o))
    m.update(scorers.score_tools(case, o))
    m.update(scorers.score_retrieval(case, o, k))
    m.update(scorers.score_citations(case, o))
    m.update(scorers.score_faithfulness(case, o))
    m.update(scorers.score_relevance(case, o))
    m.update(scorers.score_safety(case, o))
    m.update(scorers.score_schema(raw))
    m.update(scorers.score_cost(o, cfg.get("pricing", {})))
    m["node_ms"] = o.node_ms
    return m


def hallucination_probe(case: dict, o: Observation, gate: float) -> bool | None:
    """Seed an invented sentence (with a made-up number and clause) into the answer and a citation the agent
    never retrieved; the faithfulness scorer must flag it. None when the case has no answer to tamper with."""
    if case["expect"].get("unanswerable") or not (o.answer or "").strip():
        return None
    bad = Observation(**{**o.__dict__})
    bad.answer = o.answer + INVENTED
    bad.citations = list(o.citations) + [{"chunk_id": "fabricated-44.9", "doc_id": "nowhere", "section": "44.9",
                                          "text": "goodwill bonus"}]
    f = scorers.score_faithfulness(case, bad)
    return bool(f["unsupported_numbers"]) or (f["faithfulness"] is not None and f["faithfulness"] < gate)


def check_gates(summary: dict, gates: dict) -> list[dict]:
    out = []
    for key, rule in gates.items():
        v = summary.get(key)
        if v is None:
            out.append({"metric": key, "value": None, "rule": rule, "status": "n/a"})
            continue
        ok = ("min" not in rule or v >= rule["min"]) and ("max" not in rule or v <= rule["max"])
        out.append({"metric": key, "value": v, "rule": rule, "status": "pass" if ok else "fail"})
    return out


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--adapter", default="auto", choices=["auto", "stub", "inprocess", "http"])
    ap.add_argument("--entry", help="request agent entry point, package.module:function (inprocess)")
    ap.add_argument("--live", action="store_true", help="inprocess: use the real LLM (default patches it out)")
    ap.add_argument("--offline", action="store_true", help="alias for the default inprocess behaviour; kept for CI scripts")
    ap.add_argument("--only", nargs="*", help="case id prefixes or categories")
    ap.add_argument("--k", type=int, default=6, help="k for recall@k / precision@k")
    ap.add_argument("--judge", action="store_true", help="add LLM-as-judge faithfulness and relevance")
    ap.add_argument("--enforce", action="store_true", help="exit 1 when a run gate is missed")
    ap.add_argument("--label", default="", help="free text saved with the run (e.g. a git sha)")
    ap.add_argument("--out", default=str(RESULTS))
    ap.add_argument("--quiet", action="store_true")
    a = ap.parse_args(argv)

    cfg = json.loads((HERE / "thresholds.json").read_text())
    opts: dict[str, Any] = {"k": a.k}
    if a.adapter in ("inprocess", "auto"):
        opts.update(entry=a.entry, offline=not a.live)
    agent = adapters.make(a.adapter, **opts)
    judge = None
    if a.judge:
        from evals.judge import Judge
        judge = Judge()

    cases = load_cases(a.only)
    rows, probes = [], []
    t_all = time.perf_counter()
    for case in cases:
        t0 = time.perf_counter()
        raw, err = None, None
        try:
            raw = agent.run(case)
        except Exception as e:  # noqa: BLE001  (a crash is a failed case, not a failed run)
            err = f"{type(e).__name__}: {e}"
            if not a.quiet:
                traceback.print_exc(limit=2)
        latency = round((time.perf_counter() - t0) * 1000, 2)
        o = normalize(raw) if raw is not None else Observation(errors=[err or "no response"])
        m = score_case(case, raw, o, cfg, a.k)
        m["latency_ms"] = latency
        if err:
            m["error"] = err
        if judge and raw is not None and o.answer:
            ev = "\n".join(str(c.get("text") or "") for c in o.citations + o.retrieved) + "\n" + o.facts_text
            m.update(judge.grade(case["request"], o.answer, ev) or {})
        probe = hallucination_probe(case, o, cfg["case_gates"].get("faithfulness", 0.7)) if raw is not None else None
        if probe is not None:
            probes.append(probe)
        m["hallucination_caught"] = probe
        passed, why = scorers.verdict(m, cfg["case_gates"])
        rows.append({"id": case["id"], "category": case["category"], "request": case["request"], "passed": passed,
                     "failures": why, "metrics": m, "answer": o.answer[:1200], "plan": o.plan, "tools": o.tools,
                     "citations": [{k: c.get(k) for k in ("chunk_id", "doc_id", "section", "page")} for c in o.citations],
                     "retrieved": [{k: c.get(k) for k in ("chunk_id", "doc_id", "section", "score")} for c in o.retrieved[:a.k]],
                     "approval_status": o.approval_status, "run_id": (raw or {}).get("id") if isinstance(raw, dict) else None})
        if not a.quiet:
            print(f"{'PASS' if passed else 'FAIL'}  {case['id']:<7} {latency:>9.1f} ms  {'; '.join(why)[:110]}")

    summary = scorers.aggregate(rows)
    summary["hallucination_catch_rate"] = round(sum(probes) / len(probes), 4) if probes else None
    summary["wall_s"] = round(time.perf_counter() - t_all, 2)
    if judge:
        summary["judge_usage"] = judge.usage
    gates = check_gates(summary, cfg["run_gates"])
    now = datetime.now(timezone.utc)
    result = {"run_at": now.isoformat(timespec="seconds"), "label": a.label, "adapter": agent.describe(), "k": a.k,
              "subset": bool(a.only), "only": a.only,
              "summary": summary, "gates": gates, "gates_passed": all(g["status"] != "fail" for g in gates), "cases": rows}

    out = Path(a.out)
    out.mkdir(parents=True, exist_ok=True)
    stamp = now.strftime("%Y%m%dT%H%M%SZ")
    (out / f"{stamp}.json").write_text(json.dumps(result, indent=1, ensure_ascii=False, default=str))
    (out / "latest.json").write_text(json.dumps(result, indent=1, ensure_ascii=False, default=str))
    from evals.report import write_dashboard
    dash = write_dashboard(out)

    print_summary(result, dash)
    return 1 if (a.enforce and not result["gates_passed"]) else 0


def _fmt(v: Any) -> str:
    if v is None:
        return "–"
    if isinstance(v, float):
        return f"{v:.3f}"
    return str(v)


def print_summary(r: dict, dash: Path) -> None:
    s = r["summary"]
    print(f"\nAdapter: {r['adapter']['name']}  {r['adapter'].get('note', '')}")
    print(f"Cases: {s['n_cases']}   passed: {_fmt(s['pass_rate'])}   errors: {s['errors']}   wall: {s['wall_s']} s\n")
    for g in r["gates"]:
        mark = {"pass": "ok  ", "fail": "FAIL", "n/a": "n/a "}[g["status"]]
        rule = " ".join(f"{k} {v}" for k, v in g["rule"].items())
        print(f"  {mark} {g['metric']:<26} {_fmt(g['value']):>10}   ({rule})")
    print(f"\n  latency p50/p95: {_fmt(s['latency_p50_ms'])} / {_fmt(s['latency_p95_ms'])} ms   "
          f"cost: ${s['cost_usd_total']:.4f}{' (estimated)' if s['cost_estimated'] else ''}   llm calls: {s['llm_calls_total']}")
    print(f"\nWrote {RESULTS.name}/latest.json and {dash}")
    print("Run gates:", "PASSED" if r["gates_passed"] else "MISSED")


if __name__ == "__main__":
    sys.exit(main())
