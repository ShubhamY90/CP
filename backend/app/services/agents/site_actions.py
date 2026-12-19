"""Site actions for the ClaimPilot chat: the chatbot can operate the web app, not just answer.

    chat text ─▶ plan(text, role) ─▶ tool call(s) from TOOLS ─▶ the chat runs read tools at once,
                                                               shows a Confirm step for write tools
                                     write confirmed ─▶ execute(tool, args, user) ─▶ the same API logic a page uses

Tools are picked by rules first (deterministic, testable). When the rules find nothing but the text reads like a
command, the LLM may pick one tool from the same registry; its pick is validated like any other (known tool, role
allowed, every argument value present in the user's text), so it can never invent a claim id or a page.

Safety rules, enforced here and again on execute:
- Read tools (navigate, filter, open, search, prefill a form) only change what the user sees.
- Write tools change state and always need a person's Confirm in the chat. Only insurers and admins may run them.
- Nothing here approves, rejects or pays a claim or resolves a dispute. Those stay in the claims queue, where the
  four-eyes rule applies. Asking the chat to do one returns a refusal and a link to the claim.
- Pages are offered per role, mirroring the frontend's route guards.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any, Callable, Optional

from app.services.agents import intake as intake_mod

STAFF = ("insurer", "admin")
READERS = ("insurer", "admin", "auditor")


@dataclass(frozen=True)
class Tool:
    name: str
    kind: str                 # "read" | "write"
    roles: tuple[str, ...]
    description: str
    params: dict[str, str] = field(default_factory=dict)


TOOLS: dict[str, Tool] = {t.name: t for t in (
    Tool("navigate", "read", ("farmer", "insurer", "admin", "auditor"), "Open a page of the app.", {"page": "page key"}),
    Tool("filter_claims", "read", ("farmer", "insurer", "admin", "auditor"), "Show claims with one status.",
         {"status": "claim status"}),
    Tool("open_claim", "read", ("farmer", "insurer", "admin", "auditor"), "Open one claim.", {"claim_id": "claim id"}),
    Tool("search_farmers", "read", READERS, "Search the farmer registry.", {"query": "name, email or district"}),
    Tool("new_policy", "read", STAFF, "Open the new-policy form, prefilled.", {"farm_id": "optional farm id"}),
    Tool("register_farm", "read", ("farmer",), "Open the farm registration form."),
    Tool("hold_claim", "write", STAFF, "Put a claim on hold (no money moves).", {"claim_id": "claim id", "reason": "why"}),
    Tool("requeue_claim", "write", STAFF, "Send a held claim back to the approval queue.",
         {"claim_id": "claim id", "reason": "why"}),
    Tool("send_to_review", "write", STAFF,
         "Human gate: send an investigation's checked proposals to the claims queue, where they still need approval.",
         {"run_id": "agent run id", "farm_ids": "farms to send"}),
)}

# page key → (label, path per role). A role missing from the dict cannot open the page.
_INS = {"insurer": None, "admin": None}
PAGES: dict[str, tuple[str, dict[str, str]]] = {
    "dashboard": ("Dashboard", {"farmer": "/farmer", "insurer": "/insurer", "admin": "/insurer", "auditor": "/auditor"}),
    "claims": ("Claims", {"farmer": "/farmer/claims", "insurer": "/insurer/claims", "admin": "/insurer/claims",
                          "auditor": "/insurer/claims"}),
    "farms": ("My Farms", {"farmer": "/farmer/farms"}),
    "policy": ("My Policy", {"farmer": "/farmer/policy"}),
    "bank": ("Bank account", {"farmer": "/farmer/bank"}),
    "profile": ("Profile", {"farmer": "/farmer/profile"}),
    "farm_map": ("Farm map", {"farmer": "/farmer/map"}),
    "farmers": ("Farmers", {r: "/insurer/farmers" for r in READERS}),
    "policies": ("Policies", {r: "/insurer/policies" for r in READERS}),
    "map": ("Operations map", {r: "/insurer/map" for r in READERS}),
    "assistant": ("Ask ClaimPilot", {r: "/insurer/assistant" for r in STAFF}),
    "command": ("Command Centre", {r: "/insurer/command" for r in READERS}),
    "replay": ("Replay", {r: "/insurer/replay" for r in READERS}),
    "basis_risk": ("Basis Risk", {r: "/insurer/basis-risk" for r in READERS}),
    "audit": ("Audit console", {r: "/auditor/audit" for r in READERS}),
    "admin": ("Admin", {"admin": "/admin"}),
}

# Words that name a page. Checked in order, so longer phrases come first.
_PAGE_WORDS: list[tuple[str, str]] = [
    (r"command cent(?:re|er)|scenario", "command"),
    (r"basis[- ]risk", "basis_risk"),
    (r"replay|backtest", "replay"),
    (r"operations map|ops map", "map"),
    (r"farm map|map of my farms?", "farm_map"),
    (r"audit(?: console| log| trail)?", "audit"),
    (r"ask claimpilot|assistant", "assistant"),
    (r"bank(?: account| details)?", "bank"),
    (r"(?:my )?profile", "profile"),
    (r"my polic(?:y|ies)", "policy"),
    (r"polic(?:y|ies)(?: list)?", "policies"),
    (r"farmer registry|farmers", "farmers"),
    (r"my farms?|farms", "farms"),
    (r"claims?(?: queue| list)?|review queue|approval queue", "claims"),
    (r"admin(?: panel)?", "admin"),
    (r"map", "map"),
    (r"dashboard|home(?: page)?", "dashboard"),
]

STATUS_WORDS: list[tuple[str, str]] = [
    (r"on hold|held", "ON_HOLD"),
    (r"awaiting approval|pending approval|waiting (?:for )?approval|to approve|need(?:s|ing)? approval|pending", "AWAITING_APPROVAL"),
    (r"payment pending|awaiting payment", "PAYMENT_PENDING"),
    (r"under investigation|being investigated", "UNDER_INVESTIGATION"),
    (r"disputed|challenged|in dispute", "DISPUTED"),
    (r"approved", "APPROVED"),
    (r"rejected|declined", "REJECTED"),
    (r"paid", "PAID"),
    (r"recommended", "RECOMMENDED"),
]
STATUSES = {s for _, s in STATUS_WORDS} | {"CREATED"}

_NAV = re.compile(r"^\s*(?:please\s+|can you\s+|could you\s+)?(open|show(?: me)?|go(?: back)? to|take me to|navigate to|"
                  r"bring up|view|list|display|filter|find|search(?: for)?|look up|jump to|switch to|where (?:is|are))\b", re.I)
_CLAIM_ID = re.compile(r"\bclaim\s+(?:id\s+|#\s*|no\.?\s*)?([A-Za-z0-9][A-Za-z0-9_\-]{5,})\b", re.I)
_FARM_ID = re.compile(r"\bfarm\s+(?:id\s+)?([A-Z][A-Za-z0-9_\-]{1,})\b")
_HOLD = re.compile(r"\b(?:put|place|keep|move)\b[^.?!]{0,40}\bon hold\b|\bhold\b[^.?!]{0,20}\bclaim\b", re.I)
_REQUEUE = re.compile(r"\b(?:queue|requeue|re-queue|send|move|return|put|resume)\b[^.?!]{0,50}"
                      r"\b(?:review|approval|queue)\b|\bresume\b[^.?!]{0,20}\bclaim\b", re.I)
_MONEY = re.compile(r"\b(approve|authori[sz]e|disburse|release|pay|reject|deny|decline)\b|"
                    r"\bresolve\b[^.?!]{0,30}\bdispute\b", re.I)
_NEW_POLICY = re.compile(r"\b(?:create|new|add|issue|write|draft|start)\b[^.?!]{0,20}\bpolic(?:y|ies)\b", re.I)
_REGISTER = re.compile(r"\b(?:register|add|create|new)\b[^.?!]{0,20}\bfarm\b(?!er)", re.I)
_FARMER_Q = re.compile(r"\bfarmers?\s+(?:named\s+|called\s+|in\s+|from\s+)?([A-Za-z][A-Za-z .'-]{1,40}?)\s*[.?!]*$", re.I)
_REASON = re.compile(r"\b(?:because|since|reason[:\s]+)\s*(.{3,200})$", re.I)
_ASKING = re.compile(r"\b(why|explain|how come|what|reason)\b", re.I)
_COMMANDISH = re.compile(r"\b(open|show|go|take me|bring|pull up|jump|navigate|filter|list|find|search|look up|hold|queue|requeue|resume|"
                         r"register|create|new policy)\b", re.I)


@dataclass
class Plan:
    actions: list[dict[str, Any]]
    reply: str
    refusal: Optional[str] = None
    source: str = "rules"


def allowed(tool: str, role: str) -> bool:
    t = TOOLS.get(tool)
    return bool(t) and role in t.roles


def page_path(page: str, role: str) -> Optional[str]:
    entry = PAGES.get(page)
    return entry[1].get(role) if entry else None


def _status(text: str) -> Optional[str]:
    low = text.lower()
    return next((s for rx, s in STATUS_WORDS if re.search(rf"\b(?:{rx})\b", low)), None)


def _page(text: str) -> Optional[str]:
    low = text.lower()
    return next((p for rx, p in _PAGE_WORDS if re.search(rf"\b(?:{rx})\b", low)), None)


def _reason(text: str, default: str) -> str:
    m = _REASON.search(text)
    return (m.group(1).strip().rstrip(".") if m else default)[:200]


def _nice(status: str) -> str:
    return status.replace("_", " ").lower()


def build(tool: str, args: dict[str, Any], role: str, *, claim: Optional[dict] = None) -> Optional[dict[str, Any]]:
    """Turn a validated tool call into the action the chat renders. None when the role may not use it."""
    if not allowed(tool, role):
        return None
    staff_side = role in READERS
    if tool == "navigate":
        path = page_path(args["page"], role)
        if not path:
            return None
        return {"tool": tool, "kind": "read", "args": args, "path": path, "auto": True,
                "label": f"Open {PAGES[args['page']][0]}"}
    if tool == "filter_claims":
        base = page_path("claims", role)
        return {"tool": tool, "kind": "read", "args": args, "path": f"{base}?status={args['status']}", "auto": True,
                "label": f"Show {_nice(args['status'])} claims"}
    if tool == "open_claim":
        cid = args["claim_id"]
        path = f"/insurer/claims?claim={cid}" if staff_side else f"/farmer/claims/{cid}"
        return {"tool": tool, "kind": "read", "args": args, "path": path, "auto": True, "label": f"Open claim {cid}"}
    if tool == "search_farmers":
        from urllib.parse import quote
        return {"tool": tool, "kind": "read", "args": args, "path": f"/insurer/farmers?q={quote(args['query'])}",
                "auto": True, "label": f"Search farmers for \u201c{args['query']}\u201d"}
    if tool == "new_policy":
        q = f"?farmId={args['farm_id']}" if args.get("farm_id") else ""
        return {"tool": tool, "kind": "read", "args": args, "path": f"/insurer/policies/new{q}", "auto": True,
                "label": "Open the new-policy form" + (f" for farm {args['farm_id']}" if args.get("farm_id") else "")}
    if tool == "register_farm":
        return {"tool": tool, "kind": "read", "args": args, "path": "/farmer/farms/new", "auto": True,
                "label": "Open the farm registration form"}
    if tool in ("hold_claim", "requeue_claim"):
        cid = args["claim_id"]
        what = "Put claim {} on hold" if tool == "hold_claim" else "Send claim {} back to the approval queue"
        detail = ""
        if claim:
            amt = float(claim.get("recommended_amount") or 0)
            detail = f" It is {_nice(claim.get('status', ''))}" + (f", recommended \u20b9{amt:,.0f}." if amt else ".")
        after = (" No money moves, and any approvals it had are cleared." if tool == "hold_claim" else
                 " It will need a fresh approval there (two reviewers for a large claim). No money moves.")
        return {"tool": tool, "kind": "write", "args": args, "auto": False, "label": what.format(cid),
                "confirm": what.format(cid) + "?" + detail + after}
    if tool == "send_to_review":
        n = len(args.get("farm_ids") or [])
        return {"tool": tool, "kind": "write", "args": args, "auto": False,
                "label": f"Send {n} proposal(s) to the claims queue",
                "confirm": f"Send {n} checked proposal(s) to the claims queue? Each one becomes a claim that still "
                           "needs a person's approval there before anything is paid."}
    return None


def _claim_check(tool: str, claim: Optional[dict]) -> Optional[str]:
    if claim is None:
        return "I can't find that claim. Check the id on the Claims page."
    status = claim.get("status")
    if status == "DISPUTED":
        return "That claim is under dispute. A person resolves the dispute on the Claims page first."
    if tool == "hold_claim" and status not in ("UNDER_INVESTIGATION", "RECOMMENDED", "AWAITING_APPROVAL"):
        return f"That claim is {_nice(status or 'unknown')}, so it can't be put on hold."
    if tool == "requeue_claim" and status not in ("ON_HOLD", "CREATED", "RECOMMENDED", "UNDER_INVESTIGATION"):
        return f"That claim is {_nice(status or 'unknown')}, so it can't be sent back to the approval queue."
    return None


def plan(text: str, role: str, *, get_claim: Optional[Callable[[str], Optional[dict]]] = None,
         chat: Optional[Callable[[str, str], Optional[dict]]] = None) -> Optional[Plan]:
    """Site actions for a chat message, or None when the message is a question for the request agent."""
    t = (text or "").strip()
    if not t:
        return None
    cm = _CLAIM_ID.search(t)
    cid = cm.group(1) if cm and re.search(r"\d", cm.group(1)) else None
    staff = role in STAFF

    # 1. Decisions that move money or close a claim never run from the chat.
    if cid and _MONEY.search(t):
        open_it = build("open_claim", {"claim_id": cid}, role)
        if open_it:
            open_it["auto"] = False
        who = "a reviewer in the claims queue" if staff else "your insurer"
        return Plan([open_it] if open_it else [], "",
                    refusal=f"I can't approve, reject or pay claims. That is done by {who}, and large claims need a "
                            "second reviewer." + (" I can open the claim for you." if open_it else ""))

    # 2. State changes that need a Confirm. A question about a claim ("why was it held?") is not a command.
    for rx, tool in ((_HOLD, "hold_claim"), (_REQUEUE, "requeue_claim")):
        if cid and rx.search(t) and not _ASKING.search(t):
            if not staff:
                return Plan([], "", refusal="Only an insurer can change a claim's status. I can open the claim for you.")
            claim = get_claim(cid) if get_claim else None
            problem = _claim_check(tool, claim) if get_claim else None
            if problem:
                return Plan([], problem)
            default = "Put on hold from the ClaimPilot chat" if tool == "hold_claim" else "Sent back for review from the ClaimPilot chat"
            a = build(tool, {"claim_id": cid, "reason": _reason(t, default)}, role, claim=claim)
            return Plan([a], "This changes the claim, so I need your confirmation first.")

    # 3. Forms, prefilled.
    if _NEW_POLICY.search(t) and allowed("new_policy", role):
        fm = _FARM_ID.search(t)
        a = build("new_policy", {"farm_id": fm.group(1)} if fm else {}, role)
        return Plan([a], "Opening the new-policy form. Check the details and press Save yourself.")
    if _REGISTER.search(t) and allowed("register_farm", role):
        return Plan([build("register_farm", {}, role)], "Opening the farm registration form.")

    # 4. Navigation, opening, filtering, searching. Investigations and rule questions go to the request agent,
    #    even when they start with "show me".
    intent = intake_mod.parse_rules(t).intent
    agent_work = intent in ("investigate_event", "portfolio_exposure") or (
        intent == "policy_question" and intake_mod._SCHEME.search(t))
    if _NAV.search(t) and not agent_work:
        if cid and not re.search(r"\b(why|explain|reason)\b", t, re.I):
            return Plan([build("open_claim", {"claim_id": cid}, role)], f"Opening claim {cid}.")
        page = _page(t)
        status = _status(t)
        if status and page in (None, "claims"):
            a = build("filter_claims", {"status": status}, role)
            return Plan([a], f"Showing {_nice(status)} claims.")
        if page in ("farmers", None) and allowed("search_farmers", role):
            fq = _FARMER_Q.search(t)
            q = fq.group(1).strip() if fq else ""
            if q and q.lower() not in ("list", "registry", "page", "all", "the registry"):
                return Plan([build("search_farmers", {"query": q}, role)], f"Searching the farmer registry for {q}.")
        if page:
            a = build("navigate", {"page": page}, role)
            if a:
                return Plan([a], f"Opening {PAGES[page][0]}.")
            return Plan([], "", refusal=f"Your account can't open {PAGES[page][0]}.")

    # 5. Let the model pick a tool when the text reads like a command the rules missed.
    if chat and not agent_work and _COMMANDISH.search(t) and not _ASKING.search(t) and not re.search(r"\?\s*$", t):
        return _llm_plan(t, role, chat, get_claim)
    return None


_LLM_SYSTEM = (
    "You route a chat message in a crop-insurance web app to at most one tool. Reply with JSON "
    '{"tool": "<name or null>", "args": {}}. Use null when the message is a question, not a request to operate the '
    "app. Copy argument values from the message exactly; never invent ids. Tools: "
)


def _llm_plan(text: str, role: str, chat: Callable[[str, str], Optional[dict]],
              get_claim: Optional[Callable[[str], Optional[dict]]]) -> Optional[Plan]:
    tools = [t for t in TOOLS.values() if role in t.roles and t.name != "send_to_review"]
    spec = "; ".join(f"{t.name}({', '.join(f'{k}: {v}' for k, v in t.params.items())}) - {t.description}" for t in tools)
    pages = ", ".join(p for p in PAGES if page_path(p, role))
    out = chat(_LLM_SYSTEM + spec + f". Page keys: {pages}. Claim statuses: {', '.join(sorted(STATUSES))}.", text)
    if not isinstance(out, dict) or not out.get("tool"):
        return None
    tool, args = str(out["tool"]), out.get("args") or {}
    if not allowed(tool, role) or tool == "send_to_review" or not isinstance(args, dict):
        return None
    clean: dict[str, Any] = {}
    for k in TOOLS[tool].params:
        v = args.get(k)
        if v in (None, ""):
            continue
        v = str(v).strip()
        if k == "page":
            if v not in PAGES:
                return None
        elif k == "status":
            v = v.upper()
            if v not in STATUSES:
                return None
        elif k != "reason" and v.lower() not in text.lower():
            return None                           # an id or name the user never typed
        clean[k] = v
    if any(k not in clean for k in TOOLS[tool].params if k not in ("farm_id", "reason")):
        return None
    if tool in ("hold_claim", "requeue_claim"):
        claim = get_claim(clean["claim_id"]) if get_claim else None
        problem = _claim_check(tool, claim) if get_claim else None
        if problem:
            return Plan([], problem, source="llm")
        clean.setdefault("reason", "Changed from the ClaimPilot chat")
        a = build(tool, clean, role, claim=claim)
        return Plan([a], "This changes the claim, so I need your confirmation first.", source="llm") if a else None
    a = build(tool, clean, role)
    return Plan([a], a["label"] + ".", source="llm") if a else None


def review_action(run: dict, role: str) -> Optional[dict[str, Any]]:
    """After an investigation pauses at the human gate, offer the gate's decision as a confirmable chat action."""
    if run.get("status") != "awaiting_human" or not allowed("send_to_review", role):
        return None
    farms = [o["farm_id"] for o in (run.get("compliance") or {}).get("farms", [])
             if o.get("status") in ("ready_for_approval", "needs_investigation")]
    if not farms:
        return None
    return build("send_to_review", {"run_id": run["id"], "farm_ids": farms}, role)
