"""Agent API.

POST /api/agents/request           free-text business request → planned, cited, checked response
POST /api/agents/ask               chat bubble: any signed-in user; staff get /request, others scheme questions only
POST /api/agents/request/stream    same, streamed live as server-sent events (Command Centre live view)
POST /api/agents/run               slider/preset scenario (Command Centre) → same agents, no intake
POST /api/agents/runs/{id}/decision  a person approves (or rejects) the paused run's claims; the run resumes
POST /api/agents/runs/{id}/resume    continue a run that stopped mid-way (crash or restart) from its checkpoint
POST /api/agents/runs/{id}/queue-claims  older name for "approve everything that passed"
POST /api/agents/actions/execute   chat bubble: run a write action the person confirmed in the chat

Agents investigate, explain and recommend. A person decides; the claim engine sets every amount.
"""
import importlib
import json
import logging
import re
import queue as queue_mod
import threading
from typing import Optional

from fastapi import APIRouter, Depends, HTTPException
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field

from app.models.user import UserRole
from app.core.deps import require_role
from app.core.firebase_auth import get_current_user
from app.api.command import EvaluateIn, _controls
from app.services.agents import graph as agent_graph, llm as llm_mod, run_investigation, run_request, resume, queue_claims
from app.services.firestore_service import firestore_service as fs
from app.services.knowledge import retriever
from app.services.knowledge import answer as answer_mod
from app.services.agents import intake as intake_mod
from app.services.agents import site_actions
from app.services import claims as claim_engine

log = logging.getLogger(__name__)
router = APIRouter(prefix="/api/agents", tags=["agents"])
knowledge_router = APIRouter(prefix="/api/knowledge", tags=["knowledge"])

READ_ROLES = (UserRole.insurer, UserRole.admin, UserRole.auditor)
ACT_ROLES = (UserRole.insurer, UserRole.admin)


class RequestIn(BaseModel):
    text: str = Field(min_length=1, max_length=2000)
    # The request a clarifying question was about: the reply ("nagpur") is merged into it.
    follow_up_to: Optional[str] = Field(default=None, max_length=2000)

    def merged(self) -> str:
        return intake_mod.merge_follow_up(self.follow_up_to, self.text)


class DecisionIn(BaseModel):
    approve: list[str] = Field(default_factory=list)
    reject: list[str] = Field(default_factory=list)
    reason: Optional[str] = Field(default=None, max_length=500)


def _paid(policy_id: str) -> float:
    return sum(float(c.get("recommended_amount") or 0) for c in fs.list_claims_by_policy(policy_id)
               if claim_engine.is_committed(c))


def _deps() -> dict:
    return {"get_policy": fs.get_policy_by_id, "paid_for_policy": _paid,
            "claim_exists": lambda key: fs.get_claim(key) is not None, "get_claim": fs.get_claim,
            "create_claim_once": fs.create_claim_once}


def _index_policies() -> None:
    """Keep policy term sheets in the knowledge index so answers can cite a farmer's own policy."""
    try:
        retriever.add_policies(fs.list_all_policies())
    except Exception as e:  # noqa: BLE001  (search still works over the scheme documents)
        log.warning("Could not index policy term sheets: %s", e)


def _save(result: dict, uid: str) -> dict:
    result.setdefault("created_by", uid)
    try:
        fs.save_agent_run(result)
        result["saved"] = True
    except Exception:  # noqa: BLE001  (a storage problem must not hide the investigation)
        result["saved"] = False
    return result


@router.get("/status")
def status(current_user=Depends(require_role(*READ_ROLES))):
    return {**llm_mod.status(), "knowledge": retriever.stats()}


@router.post("/request")
def request(body: RequestIn, current_user=Depends(require_role(*ACT_ROLES))):
    _index_policies()
    text = body.merged()
    result = run_request(text, checkpointer=agent_graph.get_checkpointer(), **_deps())
    result["created_by"] = current_user.uid
    return _general(_save(result, current_user.uid), text)


def _sse(event: dict) -> str:
    return f"data: {json.dumps(event, default=str)}\n\n"


@router.post("/request/stream")
def request_stream(body: RequestIn, current_user=Depends(require_role(*ACT_ROLES))):
    """The request agent, streamed: every node start/end and every tool call arrives as it happens, then the
    full record (the same one /request returns). Read-only until a person confirms the human gate."""
    events: "queue_mod.Queue[Optional[dict]]" = queue_mod.Queue()
    role = _role(current_user)

    def work() -> None:
        try:
            text = body.merged()
            site = _site_plan(text, current_user)
            if site is not None:
                events.put({"type": "result", "run": site})
                return
            _index_policies()
            result = run_request(text, checkpointer=agent_graph.get_checkpointer(), on_event=events.put, **_deps())
            result["created_by"] = current_user.uid
            result = _general(_save(result, current_user.uid), text)
            offer = site_actions.review_action(result, role)
            result["actions"] = [offer] if offer else []
            events.put({"type": "result", "run": result})
        except Exception as e:  # noqa: BLE001
            log.exception("Streamed agent run failed")
            events.put({"type": "error", "detail": f"The agent run failed: {type(e).__name__}"})
        finally:
            events.put(None)

    threading.Thread(target=work, name="agent-stream", daemon=True).start()

    def gen():
        while True:
            try:
                ev = events.get(timeout=15)
            except queue_mod.Empty:
                yield ": keep-alive\n\n"
                continue
            if ev is None:
                return
            yield _sse(ev)

    return StreamingResponse(gen(), media_type="text/event-stream",
                             headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"})


@router.post("/run")
def run(body: EvaluateIn, current_user=Depends(require_role(*ACT_ROLES))):
    d = _deps()
    d.pop("get_claim")
    result = run_investigation(_controls(body), checkpointer=agent_graph.get_checkpointer(), **d)
    result["created_by"] = current_user.uid
    return _save(result, current_user.uid)


@router.get("/runs")
def runs(current_user=Depends(require_role(*READ_ROLES))):
    return fs.list_agent_runs()


@router.get("/runs/{run_id}")
def get_run(run_id: str, current_user=Depends(require_role(*READ_ROLES))):
    r = fs.get_agent_run(run_id)
    if not r:
        raise HTTPException(status_code=404, detail="Agent run not found")
    try:
        r["checkpoint"] = agent_graph.checkpoint_status(run_id, agent_graph.get_checkpointer())
    except Exception:  # noqa: BLE001
        r["checkpoint"] = {"exists": False}
    return r


def _decide(run_id: str, approve: list[str], reject: list[str], reason: Optional[str], uid: str) -> dict:
    r = fs.get_agent_run(run_id)
    if not r:
        raise HTTPException(status_code=404, detail="Agent run not found")
    if r.get("approval_status") != "awaiting_human":
        raise HTTPException(status_code=409, detail=f"Run is '{r.get('approval_status')}', nothing to decide")
    cp = agent_graph.get_checkpointer()
    if agent_graph.checkpoint_status(run_id, cp).get("paused_for_human"):
        result = resume(run_id, decision={"approve": approve, "reject": reject, "reason": reason, "by": uid},
                        checkpointer=cp, **_deps())
        result["created_by"] = r.get("created_by", uid)
        return _save(result, uid)
    # Run from before checkpointing (or checkpoint lost): queue from the stored record, same checks.
    ok = {o["farm_id"] for o in r["compliance"]["farms"] if o["status"] in ("ready_for_approval", "needs_investigation")}
    pick = {f for f in approve if f in ok}
    made = queue_claims({**r, "compliance": {"farms": [o for o in r["compliance"]["farms"] if o["farm_id"] in pick]}},
                        uid, fs.create_claim_once)
    fs.db.collection("agent_runs").document(run_id).update(
        {"queued_claim_ids": [m["claim_id"] for m in made], "approval_status": "decided", "status": "completed"})
    return {**r, "queued_claim_ids": [m["claim_id"] for m in made], "queued": made, "approval_status": "decided",
            "status": "completed"}


@router.post("/runs/{run_id}/decision")
def decision(run_id: str, body: DecisionIn, current_user=Depends(require_role(*ACT_ROLES))):
    """Human step: approve the checked proposals you choose. They become claims that still need approval in the queue."""
    if not body.approve and not body.reject:
        raise HTTPException(status_code=422, detail="Approve or reject at least one farm")
    return _decide(run_id, body.approve, body.reject, body.reason, current_user.uid)


@router.post("/runs/{run_id}/queue-claims")
def queue(run_id: str, current_user=Depends(require_role(*ACT_ROLES))):
    """Human step: send every checked proposal to the claims queue. Still needs approval there."""
    r = fs.get_agent_run(run_id)
    if not r:
        raise HTTPException(status_code=404, detail="Agent run not found")
    farms = [o["farm_id"] for o in (r.get("compliance") or {}).get("farms", [])
             if o["status"] in ("ready_for_approval", "needs_investigation")]
    result = _decide(run_id, farms, [], "Approved all checked proposals", current_user.uid)
    return {"queued": result.get("queued", []), "run": result}


@router.post("/runs/{run_id}/resume")
def resume_run(run_id: str, current_user=Depends(require_role(*ACT_ROLES))):
    """Continue a run that stopped before finishing, from its last checkpoint."""
    cp = agent_graph.get_checkpointer()
    st = agent_graph.checkpoint_status(run_id, cp)
    if not st.get("exists"):
        raise HTTPException(status_code=404, detail="No checkpoint for this run")
    if st.get("paused_for_human"):
        raise HTTPException(status_code=409, detail="This run is waiting for a human decision, not stuck")
    if not st.get("next"):
        raise HTTPException(status_code=409, detail="This run already finished")
    result = resume(run_id, checkpointer=cp, **_deps())
    return _save(result, current_user.uid)


@knowledge_router.get("/search")
def search(q: str, k: int = 6, current_user=Depends(require_role(*READ_ROLES))):
    hits = retriever.search(q, k=max(1, min(k, 20)))
    return [{key: h.get(key) for key in ("chunk_id", "doc_id", "title", "page", "section", "source", "score")}
            | {"text": h["text"][:900]} for h in hits]


@knowledge_router.get("/stats")
def knowledge_stats(current_user=Depends(require_role(*READ_ROLES))):
    return retriever.stats()


# ─── Chat bubble ──────────────────────────────────────────────────────────────

PUBLIC_DOCS = {"rwbcis", "pmfby2020", "winds2023", "claimpilot"}   # never another farmer's policy term sheet
_NOT_FOR_YOU = {
    "explain_claim": "To see why your claim got its outcome, open My Claims: each claim shows its reasons step by step. "
                     "I can explain the scheme rules behind it if you ask about them.",
    "investigate_event": "Weather events and payouts are investigated by your insurer, and your claim updates appear in "
                         "My Claims. I can answer questions about the scheme rules.",
    "portfolio_exposure": "That is an insurer question. I can answer questions about the RWBCIS and PMFBY rules.",
}


def _short(text: str, refusal: Optional[str] = None, clarification: Optional[str] = None, status: str = "completed",
           intent: str = "out_of_scope") -> dict:
    return {"status": status, "request": {"intent": intent, "text": text}, "refusal": refusal,
            "clarification": clarification, "citations": [], "answer": None, "plan": [], "route": [], "actions": []}


def _role(user) -> str:
    return str(getattr(user.role, "value", user.role))


def _pick_tool(system: str, user: str) -> Optional[dict]:
    return llm_mod.chat_json(system, user, max_tokens=200)


def _site_plan(text: str, user) -> Optional[dict]:
    """Chat messages that operate the site (open, filter, search, prefill, hold, requeue) skip the request agent."""
    role = _role(user)
    p = site_actions.plan(text, role, get_claim=fs.get_claim if role in site_actions.STAFF else None,
                          chat=_pick_tool if llm_mod.configured() else None)
    if p is None:
        return None
    if p.refusal:
        out = _short(text, refusal=p.refusal, status="out_of_scope", intent="site_action")
        out["actions"] = p.actions
        return out
    return {"status": "completed", "request": {"intent": "site_action", "text": text, "parser": p.source},
            "answer": {"summary": "", "text": p.reply, "citations": [], "unanswerable": False, "source": p.source,
                       "checks": []},
            "actions": p.actions, "citations": [], "refusal": None, "clarification": None,
            "plan": ["site_action"], "route": ["site_action"]}


GENERAL_SYSTEM = (
    "You are ClaimPilot's assistant inside a crop-insurance claims app. The person asked something outside the "
    "app's crop-insurance documents. Answer it helpfully and briefly (at most 120 words). Do NOT state any fact "
    "about a specific claim, farm, policy, payout amount or a person's account, and never say a claim is approved, "
    "paid or rejected: for those, tell them to ask about that claim or open the Claims page. "
    'Reply with a JSON object {"answer": "<plain text>"}.'
)
GENERAL_NOTE = "General answer from the language model. It is not from the scheme documents or your claim data."
_RECORD_REF = re.compile(r"\b(CLM|POL|FARM)[-_]?\w*\d", re.I)


def _general(result: dict, text: str) -> dict:
    """An off-topic question gets a plain answer instead of a refusal. Requests to approve, pay, delete or change
    access keep their refusal, and a general answer that names a claim, policy or farm record is not shown."""
    req = result.get("request") or {}
    if result.get("status") != "out_of_scope" or req.get("intent") != "out_of_scope":
        return result
    if intake_mod._FORBIDDEN.search(text) or not llm_mod.configured():
        return result
    out = llm_mod.chat_json(GENERAL_SYSTEM, text[:2000], max_tokens=400)
    answer = str((out or {}).get("answer") or "").strip()
    if not answer or _RECORD_REF.search(answer):
        return result
    return {**result, "status": "completed", "refusal": None,
            "request": {**req, "intent": "general"},
            "answer": {"summary": "", "text": answer, "citations": [], "unanswerable": False, "source": "llm_general",
                       "checks": [], "note": GENERAL_NOTE},
            "citations": [], "plan": ["general_answer"], "route": ["general_answer"]}


@router.post("/ask")
def ask(body: RequestIn, current_user=Depends(get_current_user)):
    """Chat bubble. Insurers and admins get the full request agent. Everyone else (farmers, auditors) gets
    cited answers from the scheme documents and the ClaimPilot rules only: no investigations, no claim
    data, no policy term sheets, nothing that changes anything."""
    text = body.merged()
    site = _site_plan(text, current_user)
    if site is not None:
        return site
    if current_user.role in (UserRole.insurer.value, UserRole.admin.value):
        result = request(body, current_user)
        offer = site_actions.review_action(result, _role(current_user))
        result["actions"] = [offer] if offer else []
        return result
    parsed = intake_mod.parse_rules(text)
    if parsed.refusal:
        return _general(_short(text, refusal=parsed.refusal, status="out_of_scope", intent=parsed.intent), text)
    if parsed.intent != "policy_question":
        return _short(text, refusal=_NOT_FOR_YOU.get(parsed.intent), status="out_of_scope", intent=parsed.intent)
    hits = retriever.search(text, k=6, doc_ids=agent_graph._named_docs(text) or PUBLIC_DOCS)
    hits = [h for h in hits if h["doc_id"] in PUBLIC_DOCS]
    rendered = answer_mod.render(answer_mod.compose(text, hits, abstain=True))
    by_id = {h["chunk_id"]: h for h in hits}
    citations = [{k: by_id[c].get(k) for k in ("chunk_id", "doc_id", "title", "page", "section", "source")}
                 | {"text": by_id[c]["text"][:700]} for c in rendered["citations"] if c in by_id]
    return {"status": "completed", "request": {"intent": "policy_question", "text": text},
            "answer": {"summary": "", **rendered}, "citations": citations, "refusal": None, "clarification": None,
            "plan": ["retrieve", "answer"], "route": ["retrieve", "answer"], "actions": []}


class ActionIn(BaseModel):
    tool: str = Field(max_length=40)
    args: dict = Field(default_factory=dict)
    confirmed: bool = False


@router.post("/actions/execute")
async def execute_action(body: ActionIn, current_user=Depends(get_current_user)):
    """Run a write action from the chat after the person pressed Confirm. Re-checks the role and the claim's state
    with the same rules the pages use. Nothing here approves, rejects or pays."""
    tool = site_actions.TOOLS.get(body.tool)
    if not tool or tool.kind != "write":
        raise HTTPException(status_code=422, detail="Not a chat write action")
    if not site_actions.allowed(body.tool, _role(current_user)):
        raise HTTPException(status_code=403, detail="Your role can't do that")
    if not body.confirmed:
        raise HTTPException(status_code=428, detail="Confirm this action in the chat first")
    a = body.args
    if body.tool in ("hold_claim", "requeue_claim"):
        claims_api = importlib.import_module("app.api.claims")
        cid = str(a.get("claim_id") or "")
        problem = site_actions._claim_check(body.tool, fs.get_claim(cid) if cid else None)
        if problem:
            raise HTTPException(status_code=409, detail=problem)
        reason = str(a.get("reason") or "Changed from the ClaimPilot chat")[:500]
        if len(reason) < 3:
            reason = "Changed from the ClaimPilot chat"
        action = "hold" if body.tool == "hold_claim" else "resume"
        claim = await claims_api.decide(cid, claims_api.DecisionRequest(action=action, reason=reason), current_user)
        msg = f"Claim {cid} is on hold." if action == "hold" else f"Claim {cid} is back in the approval queue."
        return {"ok": True, "tool": body.tool, "message": msg, "path": f"/insurer/claims?claim={cid}", "claim": claim}
    # send_to_review: the human gate of a paused investigation
    run_id = str(a.get("run_id") or "")
    farms = [str(f) for f in (a.get("farm_ids") or []) if isinstance(f, (str, int))]
    if not run_id or not farms:
        raise HTTPException(status_code=422, detail="Name the run and at least one farm")
    result = _decide(run_id, farms, [], "Sent to the claims queue from the ClaimPilot chat", current_user.uid)
    queued = result.get("queued") or []
    return {"ok": True, "tool": body.tool, "path": "/insurer/claims?status=AWAITING_APPROVAL",
            "message": f"{len(queued)} claim(s) are in the claims queue, waiting for a reviewer's approval.",
            "queued": queued, "run_id": run_id}
