"""Build results/dashboard.html: one self-contained page (data inlined, no server, no CDN).

    python -m evals.report            # rebuild from the results already on disk
"""
from __future__ import annotations

import json
from pathlib import Path

HERE = Path(__file__).resolve().parent
TEMPLATE = HERE / "dashboard" / "template.html"
HISTORY = 30


def _history(out: Path) -> list[dict]:
    runs = []
    for p in sorted(out.glob("2*.json"))[-HISTORY:]:
        try:
            r = json.loads(p.read_text())
        except (OSError, json.JSONDecodeError):
            continue
        s = r.get("summary", {})
        runs.append({"run_at": r.get("run_at"), "label": r.get("label"), "adapter": (r.get("adapter") or {}).get("name"),
                     "subset": bool(r.get("subset")), "n_cases": s.get("n_cases"),
                     **{k: s.get(k) for k in ("pass_rate", "intent_correct", "tool_correct", "recall_at_k", "mrr",
                                              "faithfulness", "relevance", "schema_valid", "latency_p95_ms",
                                              "cost_usd_total")}})
    return runs


def write_dashboard(out: Path) -> Path:
    latest = json.loads((out / "latest.json").read_text())
    data = {"latest": latest, "history": _history(out)}
    blob = json.dumps(data, ensure_ascii=False, default=str).replace("</", "<\\/")
    html = TEMPLATE.read_text(encoding="utf-8").replace("/*__EVAL_DATA__*/null", blob)
    dest = out / "dashboard.html"
    dest.write_text(html, encoding="utf-8")
    return dest


if __name__ == "__main__":
    print(write_dashboard(HERE / "results"))
