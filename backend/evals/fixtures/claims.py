"""Claim records for the claim-explanation cases, computed by the real claim engine (inprocess adapter only).

Each id the cases mention maps to a claim in the shape queue_claims() stores, built on a test policy:
  CLM-1042  HOLD     sensor trust below 0.6
  CLM-2207  PAY      trusted evidence, trigger crossed at the lower bound
  CLM-3310  NONE     event date outside the coverage period (REJECTED)
  CLM-0311  ADVANCE  crossing uncertain (also looked up by its policy, POL-0311)
"""
from __future__ import annotations

from datetime import date, timedelta
from typing import Any


def build_claims(policies: dict[str, dict]) -> dict[str, dict]:
    from app.services import claims as engine

    pol = dict(next(iter(policies.values())))
    trig = float(pol.get("rainfall_trigger_mm") or 30.0)
    full = float(pol.get("rainfall_max_payout_mm") or trig * 1.5)
    today = date.today()
    specs: dict[str, dict[str, Any]] = {
        "CLM-1042": dict(estimated_rainfall_mm=trig + 0.6 * (full - trig), rainfall_sigma_mm=1.0, sensor_trust=0.45),
        "CLM-2207": dict(estimated_rainfall_mm=trig + 0.5 * (full - trig), rainfall_sigma_mm=1.0, sensor_trust=0.92),
        "CLM-3310": dict(estimated_rainfall_mm=full, rainfall_sigma_mm=0.0, sensor_trust=0.9, event_date=today + timedelta(days=900)),
        "CLM-0311": dict(estimated_rainfall_mm=trig + 0.5, rainfall_sigma_mm=4.0, sensor_trust=0.85),
    }
    out = {}
    for cid, kw in specs.items():
        ev_date = kw.pop("event_date", today)
        calc = engine.calculate_claim(pol, event_id=f"eval-{cid}", event_date=ev_date, **kw)
        rec = {"id": cid, "policy_id": calc.policy_id, "farm_id": calc.farm_id, "event_id": calc.event_id,
               "status": engine.initial_status(calc), "outcome": calc.outcome,
               "recommended_amount": calc.recommended_amount, "calculation": calc.to_dict()}
        out[cid] = rec
    out["POL-0311"] = out["CLM-0311"]
    return out
