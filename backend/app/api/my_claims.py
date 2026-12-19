"""Farmer's own claims (Stage 10): list and a transparent "why this amount" view.

A farmer can only see claims on their own policies. Responses are plain-language and contain no
internal user ids or other farmers' data.
"""
from typing import Literal
from datetime import datetime, timezone

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field

from app.models.user import UserRole
from app.core.deps import require_role
from app.services import disputes as disp
from app.services.agents import llm
from app.services import farmer_view as view
from app.services.firestore_service import firestore_service as fs

router = APIRouter(prefix="/api/my", tags=["farmer-claims"])


def _profile(user) -> dict:
    p = fs.get_farmer_profile_by_uid(user.uid)
    if not p:
        raise HTTPException(status_code=404, detail="Farmer profile not found")
    return p


def _my_claims(profile: dict) -> tuple[list[dict], dict[str, dict]]:
    policies = {p["id"]: p for p in fs.list_policies_by_profile(profile["id"])}
    claims = [c for pid in policies for c in fs.list_claims_by_policy(pid)]
    claims.sort(key=lambda c: c.get("created_at", ""), reverse=True)
    return claims, policies


@router.get("/claims")
def my_claims(current_user=Depends(require_role(UserRole.farmer))):
    profile = _profile(current_user)
    claims, policies = _my_claims(profile)
    farms: dict[str, dict] = {}
    out = []
    for c in claims:
        fid = c.get("farm_id")
        if fid not in farms:
            farms[fid] = fs.get_farm_by_id(fid) or {}
        out.append(view.list_item(c, farms[fid].get("name"), (policies.get(c.get("policy_id")) or {}).get("policy_number")))
    return out


def _translated(detail: dict, lang: str) -> dict:
    """Add machine translations of the free-text fields (the AI summary, the insurer's notes). Wording of the
    amount explanation is NOT translated here: the frontend renders it from keys and the engine's numbers."""
    if lang not in llm.LANGS:
        return detail
    tr = {}
    if detail.get("ai_summary"):
        tr["ai_summary"] = llm.translate(detail["ai_summary"], lang)
    if (detail.get("decision") or {}).get("reason"):
        tr["decision_reason"] = llm.translate(detail["decision"]["reason"], lang)
    for it in detail["dispute"]["items"]:
        if it.get("response"):
            tr[f"response_{it['id']}"] = llm.translate(it["response"], lang)
    detail["translations"] = {k: v for k, v in tr.items() if v}
    detail["translation_lang"] = lang
    return detail


def _detail(claim: dict, policies: dict, lang: str = "en") -> dict:
    run = fs.get_agent_run(claim["agent_run_id"]) if claim.get("agent_run_id") else None
    payment = fs.get_payment(claim_id) if claim.get("status") == "PAID" else None
    return _translated(view.explain(claim, farm=fs.get_farm_by_id(claim.get("farm_id")),
                                    policy=policies.get(claim.get("policy_id")), run=run, payment=payment), lang)


def _own_claim(claim_id: str, user):
    claims, policies = _my_claims(_profile(user))
    claim = next((c for c in claims if c["id"] == claim_id), None)
    if not claim:                                   # not theirs and not found look identical
        raise HTTPException(status_code=404, detail="Claim not found")
    return claim, policies


@router.get("/claims/{claim_id}")
def my_claim(claim_id: str, lang: str = "en", current_user=Depends(require_role(UserRole.farmer))):
    claim, policies = _own_claim(claim_id, current_user)
    return _detail(claim, policies, lang)


class ChallengeIn(BaseModel):
    category: Literal["amount_too_low", "rejected_wrongly", "wrong_rain_data", "other"]
    reason: str = Field(min_length=10, max_length=1000)


@router.post("/claims/{claim_id}/challenge")
def challenge(claim_id: str, body: ChallengeIn, lang: str = "en", current_user=Depends(require_role(UserRole.farmer))):
    """The farmer asks for a decision to be reviewed. A person at the insurer answers it."""
    claim, policies = _own_claim(claim_id, current_user)
    problem = disp.challenge_problem(claim)
    if problem:
        raise HTTPException(status_code=409, detail=problem)
    update = disp.apply_challenge(claim, body.category, body.reason, current_user.uid)
    claim = {**claim, **fs.update_claim(claim_id, update)}
    claim["id"] = claim_id
    return _detail(claim, policies, lang)


# ─────────────────────────────────────────────────────────────────────────────
# NOTIFICATIONS
# ─────────────────────────────────────────────────────────────────────────────

# Status transitions the farmer cares about
_NOTABLE: dict[str, tuple[str, str]] = {
    "AWAITING_APPROVAL": ("📋", "Your claim is under review"),
    "APPROVED":          ("✅", "Your claim has been approved"),
    "PAID":              ("💰", "Payment has been sent to your account"),
    "REJECTED":          ("❌", "Your claim was not approved"),
    "ON_HOLD":           ("⏸️",  "Your claim has been placed on hold"),
    "UNDER_INVESTIGATION": ("🔍", "Your claim is under investigation"),
    "DISPUTED":          ("⚖️",  "Your dispute has been received"),
}

# Statuses treated as "done" — notifications for these are shown but not counted as urgent
_TERMINAL = {"PAID", "REJECTED"}


@router.get("/notifications")
def notifications(current_user=Depends(require_role(UserRole.farmer))):
    """
    Derives in-app notifications from the farmer's own claim history.
    No external service needed — reads from Firestore claim documents.

    Returns a list of notifications newest-first, and an `unread_count`
    (transitions into non-terminal statuses that happened in the last 7 days).
    """
    from datetime import timedelta
    profile = _profile(current_user)
    claims, policies = _my_claims(profile)

    cutoff = datetime.now(timezone.utc) - timedelta(days=7)
    items: list[dict] = []

    for c in claims:
        farm_id = c.get("farm_id", "")
        claim_id = c["id"]
        policy_number = (policies.get(c.get("policy_id")) or {}).get("policy_number", "")

        for h in c.get("history", []):
            to_status = h.get("to", "")
            if to_status not in _NOTABLE:
                continue

            icon, title = _NOTABLE[to_status]
            at_str = h.get("at", "")

            # Parse timestamp for recency check
            try:
                at_dt = datetime.fromisoformat(at_str.replace("Z", "+00:00"))
            except (ValueError, AttributeError):
                at_dt = datetime.min.replace(tzinfo=timezone.utc)

            is_recent = at_dt >= cutoff
            is_terminal = to_status in _TERMINAL

            items.append({
                "id": f"{claim_id}:{to_status}:{at_str}",
                "claim_id": claim_id,
                "farm_id": farm_id,
                "policy_number": policy_number,
                "status": to_status,
                "icon": icon,
                "title": title,
                "detail": h.get("reason") or "",
                "at": at_str,
                "is_recent": is_recent,
                "is_terminal": is_terminal,
            })

    # Newest first
    items.sort(key=lambda n: n["at"], reverse=True)

    # Unread = recent + non-terminal
    unread_count = sum(1 for n in items if n["is_recent"] and not n["is_terminal"])

    return {"notifications": items, "unread_count": unread_count}

