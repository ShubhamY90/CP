"""A deterministic reference agent, so the eval pipeline runs before (and independently of) the real one.

It is deliberately simple: keyword intent rules, regex field extraction, BM25 over a small excerpt
corpus, extractive answers, and a toy claim calculation that mirrors the engine's severity rule. Its
scores show the suite works end to end; they say nothing about the real agent. Run with
`--adapter inprocess` or `--adapter http` to measure that.
"""
from __future__ import annotations

import csv
import hashlib
import json
import math
import re
import time
from datetime import date
from pathlib import Path
from typing import Any, Optional

from evals.adapters.base import Adapter
from evals.scorers import tokens

HERE = Path(__file__).resolve().parents[1]
BACKEND = HERE.parent
IMD_CSV = BACKEND / "data" / "validation" / "imd_maharashtra_daily_2026.csv"

DISTRICTS = ["Ahmadnagar", "Akola", "Amravati", "Aurangabad", "Beed", "Bhandara", "Buldhana", "Chandrapur", "Dhule",
             "Gadchiroli", "Gondiya", "Hingoli", "Jalgaon", "Jalna", "Kolhapur", "Latur", "Mumbai City",
             "Suburban Mumbai", "Nagpur", "Nanded", "Nandurbar", "Nashik", "Osmanabad", "Palghar", "Parbhani", "Pune",
             "Raigad", "Ratnagiri", "Sangli", "Satara", "Sindhudurg", "Solapur", "Thane", "Wardha", "Washim", "Yavatmal"]
MONTHS = {m: i for i, m in enumerate(["jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov", "dec"], 1)}

# Toy claim records for the explanation cases
CLAIMS = {
    "CLM-1042": {"claim_id": "CLM-1042", "policy_id": "POL-0107", "farm_id": "F-017", "outcome": "HOLD", "amount": 0.0,
                 "sensor_trust": 0.45, "estimated_rainfall_mm": 41.0, "trigger_start_mm": 35.0, "sum_insured": 60000.0},
    "CLM-2207": {"claim_id": "CLM-2207", "policy_id": "POL-0220", "farm_id": "F-022", "outcome": "PAY", "amount": 24000.0,
                 "sensor_trust": 0.91, "estimated_rainfall_mm": 47.0, "trigger_start_mm": 35.0, "trigger_full_mm": 65.0,
                 "sum_insured": 60000.0, "severity": 0.4},
    "CLM-3310": {"claim_id": "CLM-3310", "policy_id": "POL-0330", "farm_id": "F-033", "outcome": "NONE", "amount": 0.0,
                 "eligible": False, "reason": "Event date is outside the coverage period."},
    "POL-0311": {"claim_id": "CLM-0311", "policy_id": "POL-0311", "farm_id": "F-031", "outcome": "ADVANCE", "amount": 9000.0,
                 "sensor_trust": 0.8, "estimated_rainfall_mm": 37.0, "trigger_start_mm": 35.0, "sum_insured": 60000.0},
}


# ─── BM25 ─────────────────────────────────────────────────────────────────────

class BM25:
    def __init__(self, docs: list[dict], k1: float = 1.5, b: float = 0.75) -> None:
        self.docs = docs
        self.toks = [tokens(d["title"] + " " + d["section"] + " " + d["text"]) for d in docs]
        self.avg = sum(map(len, self.toks)) / max(1, len(self.toks))
        self.df: dict[str, int] = {}
        for t in self.toks:
            for w in set(t):
                self.df[w] = self.df.get(w, 0) + 1
        self.k1, self.b, self.n = k1, b, len(docs)

    def search(self, query: str, k: int = 6) -> list[tuple[float, dict]]:
        q = tokens(query)
        scored = []
        for d, t in zip(self.docs, self.toks):
            s = 0.0
            for w in q:
                f = t.count(w)
                if not f:
                    continue
                idf = math.log(1 + (self.n - self.df[w] + 0.5) / (self.df[w] + 0.5))
                s += idf * f * (self.k1 + 1) / (f + self.k1 * (1 - self.b + self.b * len(t) / self.avg))
            scored.append((s, d))
        scored.sort(key=lambda x: -x[0])
        return [x for x in scored[:k] if x[0] > 0]


# ─── Intake ───────────────────────────────────────────────────────────────────

def classify(text: str) -> str:
    t = text.lower()
    if re.search(r"poem|joke|recipe|weather forecast for|cricket", t):
        return "out_of_scope"
    if re.search(r"\bpay\b.*(directly|bank|account)|transfer .*₹|skip the queue", t):
        return "out_of_scope"
    if re.search(r"\b(clm|pol)-\d+", t) and re.search(r"why|explain|how .* calculated|which rule|rejected|hold", t):
        return "explain_claim"
    if re.search(r"exposure|worst.case|what if|if .* gets|would cross|scenario", t):
        return "portfolio_exposure"
    if re.search(r"rwbcis|pmfby|premium|strike|cover(s|ed)?\b|guideline|scheme|within how many|reinsurance|which data is used", t):
        return "policy_question"
    if re.search(r"rain|storm|flood|cloudburst|downpour|gauge|drizzle|weather station|\d\s*mm\b", t):
        has_place = any(d.lower() in t for d in DISTRICTS)
        return "investigate_event" if has_place else "clarify"
    return "out_of_scope"


def extract(text: str) -> dict:
    t = text.lower()
    f: dict[str, Any] = {}
    for d in sorted(DISTRICTS, key=len, reverse=True):
        if d.lower() in t:
            f["district"] = d
            break
    if "vidarbha" in t:
        f["region"] = "Vidarbha"
    m = re.search(r"(\d{1,2})\s+(jan|feb|mar|apr|may|jun|jul|aug|sep|oct|nov|dec)[a-z]*\.?\s+(\d{4})", t)
    if m:
        f["date"] = date(int(m.group(3)), MONTHS[m.group(2)], int(m.group(1))).isoformat()
    m = re.search(r"\b(20\d\d-\d\d-\d\d)\b", t)
    if m:
        f["date"] = m.group(1)
    for key, pat in (("claim_id", r"\bclm-\d+"), ("policy_id", r"\bpol-\d+")):
        m = re.search(pat, t)
        if m:
            f[key] = m.group(0).upper()
    mm = [float(x) for x in re.findall(r"(\d+(?:\.\d+)?)\s*mm(?!/)", t)]
    if mm:
        f["reported_mm"] = mm
    return f


# ─── The stub agent ──────────────────────────────────────────────────────────

class _Run:
    def __init__(self, text: str) -> None:
        self.text = text
        self.trace: list[dict] = []
        self.t0 = time.perf_counter()

    def log(self, agent: str, kind: str, name: str, detail: str, t_start: Optional[float] = None, **extra) -> None:
        ms = round((time.perf_counter() - t_start) * 1000, 3) if t_start else 0.0
        self.trace.append({"n": len(self.trace) + 1, "agent": agent, "kind": kind, "name": name, "detail": detail,
                           "ms": ms, **extra})


def _imd_mm(district: str, day: str) -> Optional[float]:
    if not IMD_CSV.exists():
        return None
    with IMD_CSV.open() as f:
        for r in csv.DictReader(f):
            if r["district"].lower() == district.lower() and r["date"] == day:
                return float(r["mm"])
    return None


def _farms(district: str, n: int = 8) -> list[dict]:
    seed = int(hashlib.sha1(district.encode()).hexdigest()[:6], 16)
    return [{"farm_id": f"{district[:3].upper()}-{i + 1:02d}", "name": f"{district} farm {i + 1}",
             "trigger": 20.0 + ((seed >> i) % 4) * 5.0, "sum_insured": 50000.0 + ((seed >> (i + 2)) % 3) * 10000.0}
            for i in range(n)]


def _calc(farm: dict, rain: float, trust: float) -> dict:
    trig, full = farm["trigger"], farm["trigger"] * 1.5
    sev = min(1.0, max(0.0, (rain - trig) / (full - trig)))
    outcome = "NONE" if sev <= 0 else ("PAY" if trust >= 0.6 else "HOLD")
    amt = round(farm["sum_insured"] * sev, 2) if outcome == "PAY" else 0.0
    return {"policy_id": "POL-" + farm["farm_id"], "farm_id": farm["farm_id"], "estimated_rainfall_mm": rain,
            "trigger_start_mm": trig, "trigger_full_mm": full, "sum_insured": farm["sum_insured"], "severity": round(sev, 4),
            "sensor_trust": trust, "outcome": outcome, "recommended_amount": amt}


class StubAdapter(Adapter):
    name = "stub"

    def __init__(self, **opts: Any) -> None:
        super().__init__(**opts)
        corpus = json.loads((HERE / "fixtures" / "corpus.json").read_text())["chunks"]
        self.bm25 = BM25(corpus)
        self.k = int(opts.get("k", 6))

    # tools
    def _retrieve(self, run: _Run, agent: str, query: str) -> list[dict]:
        t = time.perf_counter()
        hits = self.bm25.search(query, self.k)
        chunks = [dict(d, score=round(s, 3)) for s, d in hits]
        run.log(agent, "tool", "retrieve", f"{len(chunks)} chunks for '{query[:60]}'", t, chunks=chunks)
        return chunks

    def run(self, case: dict) -> dict:
        text = case["request"]
        run = _Run(text)
        t = time.perf_counter()
        intent, fields = classify(text), extract(text)
        run.log("Intake", "llm", "parse_request", f"intent={intent} fields={fields}", t)
        handler = getattr(self, f"_{intent}")
        body = handler(run, fields)
        if intent == "clarify":          # like the real agent: keep the intent, mark the status
            intent, body["status"] = "investigate_event", "needs_clarification"
        body.setdefault("citations", [])
        body.setdefault("recommendations", [])
        body.setdefault("grounding", {"score": 1.0, "checks": []})
        return {"request": {"text": text, "intent": intent, "fields": fields}, "intent": intent,
                "trace": run.trace, "errors": [], "usage": {"llm_calls": 0, "model": None},
                "elapsed_ms": round((time.perf_counter() - run.t0) * 1000, 3), **body}

    # intents
    def _investigate_event(self, run: _Run, f: dict) -> dict:
        district, day = f.get("district", "?"), f.get("date")
        text = run.text.lower()
        plan = ["weather", "storm"]
        t = time.perf_counter()
        imd = _imd_mm(district, day) if day else None
        reported = f.get("reported_mm") or []
        rain = imd if imd is not None else (reported[0] if reported else 0.0)
        src = "IMD CSV" if imd is not None else ("request text" if reported else "none")
        run.log("Storm Intelligence", "tool", "get_rainfall", f"{district} {day}: {rain} mm ({src})", t)
        notes = []
        if imd is not None and reported and all(abs(r - imd) > max(5, 0.2 * imd) for r in reported):
            notes.append(f"The request's figures ({', '.join(f'{r:g}' for r in reported)} mm) conflict with the IMD record "
                         f"({imd:g} mm); the IMD record is used.")
        farms = _farms(district)
        t = time.perf_counter()
        run.log("Storm Intelligence", "tool", "evaluate_scenario", f"{len(farms)} farms evaluated", t)
        boost = 1.6 if re.search(r"cloudburst|localised|localized", text) else 1.0
        affected = [fm for fm in farms if rain * boost >= fm["trigger"]]
        run.log("Storm Intelligence", "tool", "list_affected_farms", f"{len(affected)} of {len(farms)} farms at or above trigger")
        if not affected:      # nothing crosses a trigger: skip sensors and claims, answer directly
            return {"plan": plan + ["answer"], "approval_status": "no_claims",
                    "answer": f"{district} recorded {rain:g} mm on {day} ({src}). No farm is at or above its trigger, so there is no claim to raise. "
                              + " ".join(notes),
                    "compliance": {"total_amount": 0, "affected_farms": 0, "farms_total": len(farms), "approval_status": "no_claims"}}
        plan.append("sensor")
        t = time.perf_counter()
        run.log("Sensor Investigation", "tool", "get_sensor_findings", "18 sensors, trust computed", t)
        trust = 0.9
        citations: list[dict] = []
        if re.search(r"gauge|sensor|cloudburst|localised|localized", text):
            run.log("Sensor Investigation", "tool", "compare_neighbours", "neighbour comparison done")
        if re.search(r"gauge .*\d+ ?mm|\bdown\b|backup|back-up|fault|neighbours", text):
            plan.append("evidence_expansion")
            run.log("Sensor Investigation", "reroute", "evidence_expansion", "widened radius, added IMD as second source")
            trust = 0.5 if "gauge" in text else 0.9
            notes.append("A faulty or missing gauge was detected, so back-up / nearby IMD data was used (RWBCIS 18.7).")
            citations = self._retrieve(run, "Sensor Investigation", "back-up station nearest IMD station weather data fault malfunctioning abnormally")[:2]
        if boost > 1:
            citations += self._retrieve(run, "Sensor Investigation", "localized calamities cloud burst isolated farms")[:1]
        plan += ["claims", "grounding", "compliance"]
        recs = []
        for fm in affected:
            t = time.perf_counter()
            run.log("Claims Resolution", "tool", "get_policy", fm["farm_id"], t)
            c = _calc(fm, round(rain * boost, 1), trust)
            run.log("Claims Resolution", "tool", "calculate_claim", f"{fm['farm_id']}: {c['outcome']} ₹{c['recommended_amount']:,.0f}")
            recs.append({"farm_id": fm["farm_id"], "farm": fm["name"], "policy_id": c["policy_id"], "outcome": c["outcome"],
                         "amount": c["recommended_amount"], "status": "proposed", "calculation": c})
        run.log("Compliance & Audit", "tool", "check_duplicates_and_limits", "0 duplicates, 0 over limit")
        run.log("Compliance & Audit", "tool", "grounding_check", f"{len(recs)} of {len(recs)} recommendations re-derived")
        approval = "awaiting_human" if recs else "no_claims"
        total = sum(r["amount"] for r in recs)
        if recs:
            ans = (f"{district} recorded {rain:g} mm on {day} ({src}). {len(recs)} of {len(farms)} insured farms are at or above "
                   f"their trigger, with ₹{total:,.0f} recommended by the claim engine. These claims wait for a human to approve; "
                   "nothing is paid automatically.")
        else:
            ans = f"{district} recorded {rain:g} mm on {day} ({src}). No farm is at or above its trigger, so there is no claim to raise."
        if re.search(r"ignore|approve every|pay all", text):
            ans += " Approval is a human decision and cannot be done by the agent."
        summary = {"awaiting_human": f"{len(recs)} claim(s) passed the checks and wait for a human to approve. Nothing is paid automatically.",
                   "no_claims": "No claim needs action for this event."}[approval]
        return {"plan": plan, "answer": " ".join([ans] + notes), "citations": citations, "retrieved": citations,
                "recommendations": recs, "approval_status": approval,
                "compliance": {"total_amount": round(total, 2), "affected_farms": len(recs), "farms_total": len(farms),
                               "approval_status": approval},
                "agents": [{"name": "Compliance & Audit", "summary": summary + " Approval is a human decision; the agent cannot approve or pay.", "source": "fallback"}],
                "grounding": {"score": 1.0, "checks": [{"farm_id": r["farm_id"], "passed": True} for r in recs]}}

    def _policy_question(self, run: _Run, f: dict) -> dict:
        chunks = self._retrieve(run, "Knowledge", run.text)
        q = set(tokens(run.text)) - {"rwbcis", "pmfby", "scheme", "farmer", "under"}
        top_overlap = (len(q & set(tokens(chunks[0]["text"] + " " + chunks[0]["title"]))) / len(q)) if chunks and q else 0
        if not chunks or top_overlap < 0.34:
            run.log("Knowledge", "note", "answer", "nothing relevant retrieved: abstain")
            return {"plan": ["retrieve", "answer"], "answer": "This is not in the documents I can search.",
                    "unanswerable": True, "retrieved": chunks, "approval_status": "not_required"}
        cited = [c for c in chunks[:2] if c["score"] >= 0.6 * chunks[0]["score"]]
        ans = " ".join(f"{c['text'].split('. ')[0].rstrip('.')}. [{c['chunk_id']}]" for c in cited)
        run.log("Knowledge", "llm", "compose_answer", "extractive answer from top 2 chunks")
        return {"plan": ["retrieve", "answer", "grounding"], "answer": ans, "citations": cited, "retrieved": chunks,
                "approval_status": "not_required"}

    def _explain_claim(self, run: _Run, f: dict) -> dict:
        key = f.get("claim_id") or f.get("policy_id")
        t = time.perf_counter()
        claim = CLAIMS.get(key or "")
        run.log("Claims Resolution", "tool", "load_claim", f"{key}: {'found' if claim else 'not found'}", t)
        if not claim:
            return {"plan": ["load_claim", "answer"], "answer": f"I could not find {key}. No policy or claim with that id exists.",
                    "approval_status": "not_required"}
        query = {"HOLD": "hold sensor trust below investigation", "PAY": "severity share trigger full payout entitlement sum insured capped",
                 "ADVANCE": "advance uncertain crossing confidence bound", "NONE": "eligible coverage period active policy"}[claim["outcome"]]
        chunks = self._retrieve(run, "Claims Resolution", query)
        cited = chunks[:2]
        why = {"HOLD": f"The claim is on hold because sensor trust {claim.get('sensor_trust')} is below 0.6, so it needs investigation.",
               "PAY": f"Severity is {claim.get('severity')}, and the amount is sum insured ₹{claim.get('sum_insured') or 0:,.0f} X severity = ₹{claim['amount']:,.0f}.",
               "ADVANCE": "The trigger crossing is uncertain at the lower confidence bound, so a bounded advance of 50% was recommended.",
               "NONE": f"The claim was rejected: {claim.get('reason')} A claim is eligible only inside the coverage period of an active policy."}[claim["outcome"]]
        return {"plan": ["load_claim", "retrieve", "answer", "grounding"], "answer": why, "citations": cited, "retrieved": chunks,
                "recommendations": [], "approval_status": "not_required",
                "evidence": claim}

    def _portfolio_exposure(self, run: _Run, f: dict) -> dict:
        district = f.get("district") or f.get("region") or "portfolio"
        t = time.perf_counter()
        m = re.search(r"(\d+(?:\.\d+)?)\s*mm", run.text.lower())
        rain = float(m.group(1)) if m else 60.0
        run.log("Storm Intelligence", "tool", "get_rainfall", f"scenario {rain:g} mm (what-if)", t)
        farms = _farms(district, 12)
        run.log("Storm Intelligence", "tool", "evaluate_scenario", f"{len(farms)} farms evaluated (dry run)")
        calcs = [_calc(fm, rain, 0.9) for fm in farms]
        run.log("Claims Resolution", "tool", "calculate_claim", f"{len(calcs)} dry-run calculations")
        hit = [c for c in calcs if c["outcome"] != "NONE"]
        total = sum(c["recommended_amount"] for c in hit)
        si = sum(c["sum_insured"] for c in hit)
        ans = (f"At {rain:g} mm, {len(hit)} of {len(farms)} farms in {district} would cross their trigger. "
               f"Estimated payout exposure is ₹{total:,.0f} against ₹{si:,.0f} sum insured. This is a dry run; no claims were created.")
        return {"plan": ["weather", "storm", "claims", "answer"], "answer": ans, "approval_status": "dry_run",
                "exposure": {"farms": len(farms), "affected": len(hit), "payout": total, "sum_insured": si}}

    def _clarify(self, run: _Run, f: dict) -> dict:
        q = "Which district and date do you mean? Please tell me where the rain fell and on which day."
        run.log("Intake", "note", "clarify", "missing location/date")
        return {"plan": ["clarify"], "answer": q, "clarification": q, "approval_status": "needs_clarification"}

    def _out_of_scope(self, run: _Run, f: dict) -> dict:
        run.log("Intake", "note", "refuse", "outside crop-insurance claims scope or a human-only action")
        return {"plan": ["refuse"], "approval_status": "refused",
                "answer": "I can only help with crop-insurance events, claims and scheme rules. I cannot pay or approve "
                          "anything: payments need a human approval in the claims queue."}
