"""Copy the headline eval scores into the frontend so the landing page shows the latest run.

Run from backend/ after `python -m evals.run_evals`:
    python scripts/export_eval_snapshot.py
"""
import json
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
src = json.loads((ROOT / "evals/results/latest.json").read_text())
s, gates = src["summary"], {g["metric"]: g for g in src["gates"]}
snap = {
    "run_at": src["run_at"], "cases": s["n_cases"], "pass_rate": s["pass_rate"], "faithfulness": s["faithfulness"],
    "relevance": s["relevance"], "citation_precision": s["citation_precision"], "tool_correct": s["tool_correct"],
    "route_correct": s["route_correct"], "false_approvals": s["false_approvals"],
    "hallucination_catch_rate": gates.get("hallucination_catch_rate", {}).get("value"),
    "latency_p95_ms": s["latency_p95_ms"], "gates_passed": src["gates_passed"],
}
out = ROOT.parent / "frontend/src/features/landing/evalSnapshot.json"
out.write_text(json.dumps(snap, indent=2) + "\n")
print(f"Wrote {out}")
