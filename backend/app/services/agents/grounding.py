"""Claim-level grounding: every proposed claim must match its sources before a person sees it.

For each recommendation the checks are:
  amount_rederived      an independent call to the claim engine reproduces the amount and outcome
  policy_match          trigger, full-payout level, sum insured and limit equal the stored policy
  evidence_match        the rainfall and sensor trust used equal the Sensor agent's farm finding
  weather_source        the rainfall index names where it came from
  explanation_numbers   every number in the written explanation appears in the calculation

A failed check blocks the claim in Compliance. The reference engine is imported here by value,
so a fault in the Claims agent's own engine call cannot also fool this check.
"""
from __future__ import annotations

import json
from datetime import date
from typing import Any, Callable, Optional

from app.services.agents import llm as llm_mod
from app.services.claims import calculate_claim as _reference_calculate


def _same(a: Any, b: Any, tol: float = 0.01) -> bool:
    if a is None or b is None:
        return a is None and b is None
    try:
        return abs(float(a) - float(b)) <= tol
    except (TypeError, ValueError):
        return a == b


def check_claim(rec: dict[str, Any], policy: Optional[dict[str, Any]], finding: Optional[dict[str, Any]],
                weather_source: Optional[str]) -> dict[str, Any]:
    calc = rec.get("calculation") or {}
    checks: list[dict[str, Any]] = []

    def add(name: str, ok: bool, detail: str) -> None:
        checks.append({"name": name, "passed": bool(ok), "detail": detail})

    if policy is None:
        add("policy_match", False, "policy record not found")
        add("amount_rederived", False, "cannot re-derive without the policy")
    else:
        full = policy.get("rainfall_max_payout_mm")
        trig = policy.get("rainfall_trigger_mm")
        ok_full = full is None or float(full) <= float(trig or 0) or _same(calc.get("trigger_full_mm"), full)
        ok = (_same(calc.get("sum_insured"), policy.get("sum_insured")) and _same(calc.get("trigger_start_mm"), trig)
              and ok_full and _same(calc.get("payout_limit"), policy.get("payout_limit")))
        add("policy_match", ok, "trigger, full-payout level, sum insured and limit match the policy" if ok
            else "calculation parameters differ from the stored policy")
        try:
            ref = _reference_calculate(
                policy, event_id=calc.get("event_id", ""), event_date=calc.get("event_date") or date.today(),
                estimated_rainfall_mm=calc.get("estimated_rainfall_mm", 0.0),
                rainfall_sigma_mm=calc.get("rainfall_sigma_mm", 0.0), sensor_trust=calc.get("sensor_trust"),
                water_level=calc.get("water_level"), already_paid=calc.get("already_paid", 0.0))
            ok = _same(ref.recommended_amount, rec.get("amount")) and ref.outcome == rec.get("outcome")
            add("amount_rederived", ok, f"engine reproduces {ref.outcome} ₹{ref.recommended_amount:,.0f}" if ok
                else f"engine gives {ref.outcome} ₹{ref.recommended_amount:,.0f}, proposal says {rec.get('outcome')} ₹{float(rec.get('amount') or 0):,.0f}")
        except Exception as e:  # noqa: BLE001
            add("amount_rederived", False, f"re-derivation failed: {type(e).__name__}")

    if finding is None:
        add("evidence_match", False, "no sensor finding for this farm")
    else:
        ok = (_same(calc.get("estimated_rainfall_mm"), round(float(finding.get("estimated_mm_hr") or 0), 2))
              and _same(calc.get("sensor_trust"), None if finding.get("trust") is None else round(float(finding["trust"]), 3), 0.001))
        add("evidence_match", ok, "rainfall estimate and sensor trust match the Sensor agent's finding" if ok
            else "rainfall or trust used differs from the evidence")
    add("weather_source", bool(weather_source), f"rainfall index source: {weather_source}" if weather_source
        else "rainfall index has no recorded source")
    derived = {k: round(float(calc[k]) * 100) for k in ("severity", "severity_lower", "severity_upper") if calc.get(k) is not None}
    bad = llm_mod.unsupported_numbers(rec.get("explanation") or "", json.dumps({**calc, "pct": derived}, default=str))
    add("explanation_numbers", not bad, "every number in the explanation is in the calculation" if not bad
        else f"explanation numbers not in the calculation: {bad[:4]}")
    return {"farm_id": rec.get("farm_id"), "farm": rec.get("farm"), "passed": all(c["passed"] for c in checks),
            "checks": checks}


def check_all(recs: list[dict[str, Any]], get_policy: Callable[[str], Optional[dict]],
              findings: list[dict[str, Any]], weather_source: Optional[str]) -> dict[str, Any]:
    by_farm = {f["farm_id"]: f for f in findings}
    claims = []
    for r in recs:
        try:
            policy = get_policy(r["policy_id"])
        except Exception:  # noqa: BLE001
            policy = None
        claims.append(check_claim(r, policy, by_farm.get(r["farm_id"]), weather_source))
    total = sum(len(c["checks"]) for c in claims)
    passed = sum(ch["passed"] for c in claims for ch in c["checks"])
    return {"score": round(passed / total, 3) if total else 1.0, "passed": all(c["passed"] for c in claims),
            "claims": claims, "failed_farms": [c["farm_id"] for c in claims if not c["passed"]]}
