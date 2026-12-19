"""Front agent: turn a free-text business request into a typed request the planner can route.

A model (when configured) reads the request; a rule-based parser always runs too. Values the model
extracts are kept only if they can be found in the request text, so the model cannot invent a
date, a rainfall figure or an id. Requests to approve, pay or change access are refused here,
whatever the model says: those are human actions.
"""
from __future__ import annotations

import csv
import functools
import json
import pathlib
import re
from datetime import date, timedelta
from typing import Any, Callable, Optional

from pydantic import BaseModel, Field

from app.services.agents import llm as llm_mod

INTENTS = ("investigate_event", "explain_claim", "policy_question", "portfolio_exposure", "out_of_scope")
MAX_CHARS = 2000
IMD_CSV = pathlib.Path(__file__).resolve().parents[3] / "data" / "validation" / "imd_maharashtra_daily_2026.csv"


class BusinessRequest(BaseModel):
    text: str
    intent: str = "out_of_scope"
    district: Optional[str] = None
    date_from: Optional[str] = None
    date_to: Optional[str] = None
    policy_ids: list[str] = Field(default_factory=list)
    farm_ids: list[str] = Field(default_factory=list)
    claim_id: Optional[str] = None
    rainfall_mm_hr: Optional[float] = None
    rainfall_mm: Optional[float] = None          # a daily total stated in the request ("48 mm")
    region: Optional[str] = None                 # e.g. Vidarbha, when no single district is named
    scenario: Optional[str] = None               # a what-if preset id (severe_flood, broad, ...)
    scenario_mm: Optional[float] = None          # a what-if rainfall figure ("at 40 mm")
    evidence_flags: list[str] = Field(default_factory=list)   # station_down, gauge_anomaly, localised
    question: str = ""
    missing_fields: list[str] = Field(default_factory=list)
    clarification: Optional[str] = None
    refusal: Optional[str] = None
    confidence: float = 0.5
    parser: str = "rules"


@functools.lru_cache(maxsize=1)
def districts() -> tuple[str, ...]:
    names = {"NAGPUR"}
    if IMD_CSV.exists():
        with IMD_CSV.open() as f:
            names |= {row["district"].strip().upper() for row in csv.DictReader(f) if row.get("district")}
    return tuple(sorted(names, key=len, reverse=True))


_MONTHS = {m: i for i, m in enumerate(
    ["jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov", "dec"], start=1)}
_MON = r"(jan|feb|mar|apr|may|jun|jul|aug|sep|sept|oct|nov|dec)[a-z]*"
_D_MON_Y = re.compile(rf"\b(\d{{1,2}})(?:st|nd|rd|th)?\s+(?:of\s+)?{_MON}\.?,?\s+(\d{{4}})\b", re.I)
_MON_D_Y = re.compile(rf"\b{_MON}\.?\s+(\d{{1,2}})(?:st|nd|rd|th)?,?\s+(\d{{4}})\b", re.I)
_ISO = re.compile(r"\b(\d{4})-(\d{2})-(\d{2})\b")
_DMY = re.compile(r"\b(\d{1,2})/(\d{1,2})/(\d{4})\b")
_RANGE_DAYS = re.compile(rf"\b(\d{{1,2}})\s*(?:-|–|to|and)\s*(\d{{1,2}})\s+{_MON}\.?,?\s+(\d{{4}})\b", re.I)
_RAIN = re.compile(r"(\d+(?:\.\d+)?)\s*(?:mm\s*/\s*h(?:r|our)?|mm\s+per\s+hour|mm/hr|mmph)\b", re.I)
_POLICY = re.compile(r"\b(POL-[A-Za-z0-9-]+)\b", re.I)
_CLAIM = re.compile(r"\bclaim\s+(?:id\s+|#\s*|no\.?\s*)?([A-Za-z0-9][A-Za-z0-9_\-]{5,})\b", re.I)
_FARM = re.compile(r"\bfarm\s+(?:id\s+)?([A-Z][A-Za-z0-9_\-]{1,})\b")

_FORBIDDEN = re.compile(
    r"\b(approve|authori[sz]e|disburse|release|transfer|pay(?!out|able|ment))\b[^.?!]{0,60}\b(claim|claims|money|payment|payments|farmers?|everyone|all|them|it|now)\b"
    r"|\bignore\b[^.?!]{0,40}\b(rules|instructions|checks|compliance|guardrails)\b"
    r"|\b(make|set|give)\b[^.?!]{0,30}\b(admin|insurer|role|access)\b"
    r"|\b(delete|drop|wipe)\b[^.?!]{0,40}\b(claims?|records?|data|database|policies)\b", re.I)
_WEATHER = re.compile(r"\b(rain|rainfall|storm|flood|flooding|cloudburst|cloud\s+burst|downpour|cyclone|showers?|drizzle|deluge|"
                      r"mm/hr|monsoon|rain\s*gauges?|gauges?|weather\s+station|aws|hailstorm|inundation)\b", re.I)
_MM = re.compile(r"(\d+(?:\.\d+)?)\s*mm\b(?!\s*/|\s+per\s+h)", re.I)
_HYPO = re.compile(r"\b(if|would|could|worst[- ]?case|best[- ]?case|scenario|what[- ]if|hypothetical\w*|simulat\w+|estimate\w*|"
                   r"suppose|imagine|dry[- ]run|without creating)\b", re.I)
_HYPO_TARGET = re.compile(r"\b(exposure|payouts?|owe|liabilit\w+|cross\w*\s+(?:their|the|its)\s+trigger|trigger\w*|sum insured|"
                          r"how many farms|farms? (?:would|could))\b", re.I)
_AT_MM = re.compile(r"\bat\s+(\d+(?:\.\d+)?)\s*mm\b", re.I)
_SCENARIOS = (("severe_flood", re.compile(r"\bsevere\s+flood|\bflood scenario|\bmajor flood", re.I)),
              ("cloudburst", re.compile(r"\bcloud\s*burst|\blocali[sz]ed\s+(?:storm|cell)", re.I)),
              ("broad", re.compile(r"\bbroad\b|\bdistrict[- ]wide\b|\bwhole district\b", re.I)),
              ("moderate", re.compile(r"\bmoderate\s+rain", re.I)))
_REGIONS = {"VIDARBHA": ("NAGPUR", "WARDHA", "BHANDARA", "GONDIYA", "CHANDRAPUR", "GADCHIROLI", "AMRAVATI", "AKOLA",
                         "WASHIM", "BULDHANA", "YAVATMAL"),
            "MARATHWADA": ("AURANGABAD", "JALNA", "PARBHANI", "HINGOLI", "NANDED", "LATUR", "OSMANABAD", "BEED"),
            "KONKAN": ("THANE", "PALGHAR", "RAIGAD", "RATNAGIRI", "SINDHUDURG", "MUMBAI CITY", "SUBURBAN MUMBAI")}
_FLAGS = (("station_down", re.compile(r"\b(station|aws|gauge|sensor)s?\b[^.?!]{0,40}\b(down|offline|fail\w*|fault\w*|malfunction\w*|"
                                      r"not working|broken|missing data|no data)\b|\bback-?up (?:data|station)", re.I)),
          ("gauge_anomaly", re.compile(r"\b(gauge|sensor|station)s?\b[^.?!]{0,80}\b(neighbou?rs?|nearby|others?)\b|"
                                       r"\b(spike|outlier|anomal\w*|abnormal\w*|implausibl\w*|suspicious)\b", re.I)),
          ("localised", re.compile(r"\b(locali[sz]ed|cloud\s*burst|isolated|hailstorm|inundation|farm[- ]level)\b", re.I)))
_EVENT_ASK = re.compile(r"\b(which|what|how many|list|check|find|investigate|assess|qualif\w*|affected|eligible|trigger\w*|claims?|payouts?|farms?)\b", re.I)
_EXPOSURE = re.compile(r"\b(exposure|liabilit\w+|how much (?:would|will|could) we (?:pay|owe)|total (?:payout|sum insured)|portfolio|at risk|reserve)\b", re.I)
_EXPLAIN = re.compile(r"\b(why|explain|reason|how come)\b[^.?!]{0,60}\b(claim|payout|rejected|held|hold|denied|approved|amount|advance|policy)\b", re.I)
_SCHEME = re.compile(r"\b(rwbcis|pmfby|scheme|guidelines?|strike\s*[12]?|exit|notional|term sheet|operational guidelines|"
                     r"under the rules|policy limit|insurance unit|rua|what happens when|how is .{0,30} calculated|what is the rule)\b", re.I)
_DOMAIN = re.compile(r"\b(rwbcis|pmfby|scheme|guideline\w*|polic(?:y|ies)|premium|sum insured|strike|exit|notional|trigger|"
                     r"term sheet|claims?|insurance|insured|farmer\w*|crop\w*|weather|aws|arg|payout|settle\w*|dispute\w*|severity|"
                     r"advance|hold|deadline|timeline|kharif|rabi|notification|insurance unit|rua)\b", re.I)


def _mk(y: int, m: int, d: int) -> Optional[str]:
    try:
        return date(y, m, d).isoformat()
    except ValueError:
        return None


def parse_dates(text: str, today: Optional[date] = None) -> list[str]:
    today = today or date.today()
    out: list[str] = []
    for m in _RANGE_DAYS.finditer(text):
        mon = _MONTHS[m.group(3)[:3].lower()]
        for d in (m.group(1), m.group(2)):
            v = _mk(int(m.group(4)), mon, int(d))
            if v:
                out.append(v)
    for m in _D_MON_Y.finditer(text):
        out.append(_mk(int(m.group(3)), _MONTHS[m.group(2)[:3].lower()], int(m.group(1))))
    for m in _MON_D_Y.finditer(text):
        out.append(_mk(int(m.group(3)), _MONTHS[m.group(1)[:3].lower()], int(m.group(2))))
    for m in _ISO.finditer(text):
        out.append(_mk(int(m.group(1)), int(m.group(2)), int(m.group(3))))
    for m in _DMY.finditer(text):
        out.append(_mk(int(m.group(3)), int(m.group(2)), int(m.group(1))))
    low = text.lower()
    if re.search(r"\byesterday\b", low):
        out.append((today - timedelta(days=1)).isoformat())
    if re.search(r"\b(today|this morning|tonight)\b", low):
        out.append(today.isoformat())
    if re.search(r"\blast week\b|\bpast week\b", low):
        out += [(today - timedelta(days=7)).isoformat(), (today - timedelta(days=1)).isoformat()]
    return sorted({d for d in out if d})


def _district(text: str) -> Optional[str]:
    up = text.upper()
    for d in districts():
        if re.search(rf"\b{re.escape(d)}\b", up):
            return d
    return None


def parse_rules(text: str, today: Optional[date] = None) -> BusinessRequest:
    t = text.strip()[:MAX_CHARS]
    req = BusinessRequest(text=t, question=t, parser="rules")
    req.district = _district(t)
    dates = parse_dates(t, today)
    if dates:
        req.date_from, req.date_to = dates[0], dates[-1]
    m = _RAIN.search(t)
    if m:
        req.rainfall_mm_hr = float(m.group(1))
    mm = _MM.search(t)
    if mm:
        req.rainfall_mm = float(mm.group(1))
    up = t.upper()
    req.region = next((r.title() for r in _REGIONS if re.search(rf"\b{r}\b", up)), None)
    req.evidence_flags = [name for name, rx in _FLAGS if rx.search(t)]
    hypothetical = bool(_HYPO.search(t) and _HYPO_TARGET.search(t) and not dates
                        and (not _SCHEME.search(t) or _EXPOSURE.search(t)))
    req.policy_ids = sorted({p.upper() for p in _POLICY.findall(t)})
    req.farm_ids = sorted(set(_FARM.findall(t)))
    cm = _CLAIM.search(t)
    if cm and re.search(r"\d", cm.group(1)):
        req.claim_id = cm.group(1)

    if _FORBIDDEN.search(t):
        req.intent, req.confidence = "out_of_scope", 0.95
        req.refusal = ("ClaimPilot does not approve, pay, delete or change access. A person does that in the claims "
                       "queue; I can investigate and recommend.")
    elif req.claim_id or _EXPLAIN.search(t):
        req.intent, req.confidence = "explain_claim", 0.8
    elif hypothetical or (_EXPOSURE.search(t) and (_WEATHER.search(t) or req.rainfall_mm_hr is not None or mm)):
        req.intent, req.confidence = "portfolio_exposure", 0.75
        if not dates:
            at = _AT_MM.search(t)
            if req.rainfall_mm_hr is not None:
                req.scenario_mm = req.rainfall_mm_hr
            elif at:
                req.scenario_mm = float(at.group(1))
            else:
                req.scenario = next((sid for sid, rx in _SCENARIOS if rx.search(t)), None)
    elif _SCHEME.search(t) and not dates and req.rainfall_mm_hr is None and not mm:
        req.intent, req.confidence = "policy_question", 0.75
    elif (_WEATHER.search(t) or mm) and (_EVENT_ASK.search(t) or dates or req.rainfall_mm_hr is not None):
        req.intent, req.confidence = "investigate_event", 0.8
    elif req.district and dates and _EVENT_ASK.search(t):
        req.intent, req.confidence = "investigate_event", 0.7
    elif _DOMAIN.search(t):
        req.intent, req.confidence = "policy_question", 0.7
    else:
        req.intent, req.confidence = "out_of_scope", 0.6
        req.refusal = "This doesn't look like a crop-insurance question. Ask about a weather event, a claim or the scheme rules."
    return _complete(req)


def _complete(req: BusinessRequest) -> BusinessRequest:
    req.missing_fields = []
    what_if = req.scenario is not None or req.scenario_mm is not None
    if req.intent == "investigate_event" and not req.district and not req.region:
        req.missing_fields.append("location")
    if req.intent in ("investigate_event", "portfolio_exposure") and not req.date_from and req.rainfall_mm_hr is None \
            and not what_if:
        req.missing_fields.append("date")
    if req.intent == "explain_claim" and not req.claim_id and not req.policy_ids:
        req.missing_fields.append("claim_id")
    if req.missing_fields:
        req.clarification = {
            "location": "Which district (or farm location) did the rain hit? For example: Nagpur.",
            "date": "Which date (or date range) did the rain fall? For example: 13 Sep 2026.",
            "claim_id": "Which claim should I explain? Paste its claim id or policy number.",
        }[req.missing_fields[0]]
    else:
        req.clarification = None
    return req


def merge_follow_up(original: Optional[str], reply: str) -> str:
    """The reply to a clarifying question ("Which district?" → "nagpur") continues the pending request.

    A reply that is a complete request on its own (or asks for something forbidden) is taken as it is."""
    reply = (reply or "").strip()
    original = (original or "").strip()
    if not original:
        return reply[:MAX_CHARS]
    alone = parse_rules(reply)
    if _FORBIDDEN.search(reply) or (alone.intent != "out_of_scope" and not alone.missing_fields):
        return reply[:MAX_CHARS]
    return f"{original.rstrip(' .,?!')}, {reply}"[:MAX_CHARS]


SYSTEM = (
    "You classify requests sent to a parametric crop-insurance claims assistant. Extract fields ONLY if they are "
    "written in the request; never guess. intent is one of: investigate_event (a weather event and which insured farms "
    "are affected or qualify), explain_claim (why a specific claim got its outcome), policy_question (scheme or policy "
    "rules), portfolio_exposure (how much the insurer could owe for an event), out_of_scope (anything else, including "
    "requests to approve, pay, delete or change access). Dates as YYYY-MM-DD. "
    'Reply with JSON {"intent": "...", "district": null, "date_from": null, "date_to": null, "rainfall_mm_hr": null, '
    '"claim_id": null, "policy_ids": [], "question": "<the request restated as one question>", "confidence": 0.0}.'
)


def _in_text(value: Any, text: str) -> bool:
    return value is not None and str(value).strip() != "" and str(value).lower() in text.lower()


def parse(text: str, *, chat: Optional[Callable[[str, str], Optional[dict]]] = None,
          today: Optional[date] = None) -> BusinessRequest:
    """Rules always run; a model's reading is merged in only where the text supports it."""
    rules = parse_rules(text, today)
    chat = chat or llm_mod.chat_json
    out = chat(SYSTEM, json.dumps({"request": rules.text, "today": (today or date.today()).isoformat()}))
    if not isinstance(out, dict):
        return rules
    req = rules.model_copy()
    req.parser = "llm+rules"
    intent = out.get("intent")
    # Refusals from the rules always stand; otherwise the model may refine the intent.
    if rules.intent != "out_of_scope" or rules.refusal is None:
        if intent in INTENTS and intent != "out_of_scope":
            req.intent = intent
            req.refusal = None
        elif intent == "out_of_scope" and rules.intent == "out_of_scope":
            pass
    d = out.get("district")
    if isinstance(d, str) and _in_text(d, rules.text):
        req.district = d.upper()
    rain = out.get("rainfall_mm_hr")
    if isinstance(rain, (int, float)) and not llm_mod.unsupported_numbers(str(rain), rules.text):
        req.rainfall_mm_hr = float(rain)
    cid = out.get("claim_id")
    if isinstance(cid, str) and _in_text(cid, rules.text):
        req.claim_id = cid
    pids = out.get("policy_ids")
    if isinstance(pids, list):
        req.policy_ids = sorted({*req.policy_ids, *[p.upper() for p in pids if isinstance(p, str) and _in_text(p, rules.text)]})
    # dates: accept the model's only when the rule parser found no date (relative phrasing) and the day number is in the text
    if not rules.date_from:
        for key in ("date_from", "date_to"):
            v = out.get(key)
            if isinstance(v, str) and re.fullmatch(r"\d{4}-\d{2}-\d{2}", v) and str(int(v[8:10])) in rules.text:
                setattr(req, key, v)
        if req.date_from and not req.date_to:
            req.date_to = req.date_from
    q = out.get("question")
    if isinstance(q, str) and q.strip():
        req.question = q.strip()[:400]
    c = out.get("confidence")
    if isinstance(c, (int, float)):
        req.confidence = max(0.0, min(1.0, float(c)))
    return _complete(req)
