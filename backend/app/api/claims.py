"""Claim endpoints (Stage 8): deterministic calculation, idempotent creation, human decisions.

All amounts are simulations. No money moves here; payment is Stage 9.
"""
from datetime import date, datetime, timezone
from typing import Literal, Optional

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field

from app.core.config import settings
from app.models.user import UserRole
from app.core.deps import require_role
from app.services import claims as engine
from app.services import payments as pay
from app.services import disputes as disp
from app.services.firestore_service import firestore_service

router = APIRouter(prefix="/api/claims", tags=["claims"])

READ_ROLES = (UserRole.insurer, UserRole.admin, UserRole.auditor)
DECIDE_ROLES = (UserRole.insurer, UserRole.admin)

# Statuses whose recommended amount counts as already committed against the policy cap.
COMMITTED = {"APPROVED", "PAYMENT_PENDING", "PAID"}   # kept for imports; use engine.is_committed


class ClaimRequest(BaseModel):
    policy_id: str
    event_id: str = Field(min_length=1)
    event_date: Optional[date] = None
    estimated_rainfall_mm: float
    rainfall_sigma_mm: float = 0.0
    sensor_trust: Optional[float] = Field(default=None, ge=0, le=1)
    water_level: Optional[float] = None
    dry_run: bool = True   # calculate only; set false to create the claim record


class DecisionRequest(BaseModel):
    action: Literal["approve", "hold", "reject", "investigate", "resume"]
    reason: str = Field(min_length=3, max_length=500)


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


@router.post("/calculate")
async def calculate(body: ClaimRequest, current_user=Depends(require_role(*DECIDE_ROLES))):
    """Calculate (and optionally record) a claim. Deterministic and idempotent."""
    policy = firestore_service.get_policy_by_id(body.policy_id)
    if not policy:
        raise HTTPException(status_code=404, detail="Policy not found")

    paid = sum(
        float(c.get("recommended_amount") or 0)
        for c in firestore_service.list_claims_by_policy(policy["id"])
        if engine.is_committed(c)
    )
    calc = engine.calculate_claim(
        policy,
        event_id=body.event_id,
        event_date=body.event_date or date.today(),
        estimated_rainfall_mm=body.estimated_rainfall_mm,
        rainfall_sigma_mm=body.rainfall_sigma_mm,
        sensor_trust=body.sensor_trust,
        water_level=body.water_level,
        already_paid=paid,
    )
    result: dict = {"calculation": calc.to_dict(), "claim": None, "created": False}
    if body.dry_run or calc.outcome == "NONE":
        return result

    status = engine.initial_status(calc)
    record = {
        "policy_id": calc.policy_id,
        "farm_id": calc.farm_id,
        "farmer_profile_id": policy.get("farmer_profile_id"),
        "event_id": body.event_id,
        "status": status,
        "outcome": calc.outcome,
        "recommended_amount": calc.recommended_amount,
        "calculation": calc.to_dict(),
        "decision_reason": None,
        "history": [{"at": _now(), "by": current_user.uid, "from": None, "to": status,
                     "reason": "Claim created by deterministic engine"}],
        "created_at": _now(),
        "created_by": current_user.uid,
    }
    claim, created = firestore_service.create_claim_once(calc.idempotency_key, record)
    result.update(claim=claim, created=created)
    return result


@router.get("")
async def list_claims(status: Optional[str] = None, current_user=Depends(require_role(*READ_ROLES))):
    return firestore_service.list_claims(status)


@router.get("/stats/summary")
async def stats(current_user=Depends(require_role(*READ_ROLES))):
    """Dashboard counters and amounts."""
    return pay.portfolio_stats(firestore_service.list_claims(), firestore_service.list_payments())


@router.get("/payments/all")
async def list_payments(current_user=Depends(require_role(*READ_ROLES))):
    return firestore_service.list_payments()


@router.get("/reconciliation/report")
async def reconciliation(current_user=Depends(require_role(*READ_ROLES))):
    """Check that paid claims and payment records agree."""
    return pay.reconcile(firestore_service.list_claims(), firestore_service.list_payments())


@router.post("/{claim_id}/pay")
async def pay_claim(claim_id: str, current_user=Depends(require_role(*DECIDE_ROLES))):
    """Release payment for an APPROVED claim (once only).

    sim mode: recorded as a simulated payment and the claim is PAID (simulated).
    Razorpay mode: an order is created and the claim waits in PAYMENT_PENDING; only the signed
    webhook (POST /api/premium/webhook) moves it to PAID. The payer must not be the sole approver."""
    claim = firestore_service.get_claim(claim_id)
    if not claim:
        raise HTTPException(status_code=404, detail="Claim not found")

    if claim["status"] == "PAID":   # idempotent replay: return the original payment
        return {"claim": claim, "payment": firestore_service.get_payment(claim_id), "created": False}

    profile_id = claim.get("farmer_profile_id")
    if not profile_id:                       # older/agent-queued claims: the policy knows the farmer
        pol = firestore_service.get_policy_by_id(claim.get("policy_id") or "")
        profile_id = (pol or {}).get("farmer_profile_id")
        if profile_id:
            claim["farmer_profile_id"] = profile_id
            firestore_service.update_claim(claim_id, {"farmer_profile_id": profile_id})
    if claim["status"] == "PAYMENT_PENDING":  # replay while waiting for the provider
        return {"claim": claim, "payment": firestore_service.get_payment(claim_id), "created": False}
    bank = firestore_service.get_bank_account_by_profile(profile_id or "")
    problems = pay.validate_payable(claim, bank)
    if problems:
        raise HTTPException(status_code=409, detail=" ".join(problems))
    refusal = pay.check_payer(claim, current_user.uid)
    if refusal:
        raise HTTPException(status_code=403, detail=refusal)

    try:
        record = pay.build_payment_record(claim, bank, current_user.uid)
    except pay.PaymentProviderError as e:
        raise HTTPException(status_code=502, detail=str(e))
    payment, created = firestore_service.create_payment_once(claim_id, record)
    if not created:
        raise HTTPException(status_code=409, detail="A payment already exists for this claim.")

    history = list(claim.get("history", []))
    now = _now()
    ref = payment["transaction_ref"]
    if payment.get("razorpay_order_id"):
        history.append({"at": now, "by": current_user.uid, "from": "APPROVED", "to": "PAYMENT_PENDING",
                        "reason": f"Razorpay order {ref} created; waiting for the provider to confirm payment"})
        updated = firestore_service.update_claim(claim_id, {
            "status": "PAYMENT_PENDING", "history": history, "transaction_ref": ref, "paid_by": current_user.uid,
            "payment_simulated": False,
        })
        return {"claim": updated, "payment": payment, "created": True}
    history.append({"at": now, "by": current_user.uid, "from": "APPROVED", "to": "PAYMENT_PENDING",
                    "reason": f"Simulated payment initiated: {ref}"})
    history.append({"at": now, "by": current_user.uid, "from": "PAYMENT_PENDING", "to": "PAID",
                    "reason": f"PAID (simulated): {ref}. No money moved."})
    updated = firestore_service.update_claim(claim_id, {
        "status": "PAID", "history": history, "transaction_ref": ref, "paid_at": now, "paid_by": current_user.uid,
        "payment_simulated": True,
    })
    return {"claim": updated, "payment": payment, "created": True}


def confirm_settlement(order_id: str, payment_id: str, source: str) -> bool:
    """Apply a provider-confirmed claim payment once (called by the signed webhook). True if it did the work."""
    payment = firestore_service.find_payment_by_order(order_id)
    if not payment:
        return False
    if payment.get("status") == "CAPTURED":
        return False
    claim_id = payment["claim_id"]
    claim = firestore_service.get_claim(claim_id)
    now = _now()
    firestore_service.update_payment(claim_id, {"status": "CAPTURED", "razorpay_payment_id": payment_id,
                                                "confirmed_at": now, "confirmed_by": source})
    if claim and claim.get("status") == "PAYMENT_PENDING":
        history = list(claim.get("history", []))
        history.append({"at": now, "by": source, "from": "PAYMENT_PENDING", "to": "PAID",
                        "reason": f"Razorpay confirmed payment {payment_id} for order {order_id}"})
        firestore_service.update_claim(claim_id, {"status": "PAID", "history": history, "paid_at": now,
                                                  "payment_simulated": False})
    return True


@router.get("/{claim_id}")
async def get_claim(claim_id: str, current_user=Depends(require_role(*READ_ROLES))):
    claim = firestore_service.get_claim(claim_id)
    if not claim:
        raise HTTPException(status_code=404, detail="Claim not found")
    return claim


_ACTION_TO_STATUS = {
    "approve": "APPROVED", "hold": "ON_HOLD", "reject": "REJECTED", "investigate": "UNDER_INVESTIGATION",
    "resume": "AWAITING_APPROVAL",   # investigation finished: back to the approval queue
}


@router.post("/{claim_id}/decision")
async def decide(claim_id: str, body: DecisionRequest, current_user=Depends(require_role(*DECIDE_ROLES))):
    """A human reviewer approves, holds, rejects or sends a claim for investigation."""
    claim = firestore_service.get_claim(claim_id)
    if not claim:
        raise HTTPException(status_code=404, detail="Claim not found")

    new_status = _ACTION_TO_STATUS[body.action]
    current = claim["status"]
    if current == "DISPUTED":
        raise HTTPException(status_code=409, detail="This claim is under dispute. Resolve the dispute first.")
    if not engine.can_transition(current, new_status):
        raise HTTPException(status_code=409, detail=f"Cannot move claim from {current} to {new_status}")
    if body.action == "approve" and float(claim.get("recommended_amount") or 0) <= 0:
        raise HTTPException(status_code=409, detail="Nothing to approve: recommended amount is zero")

    history = list(claim.get("history", []))
    now = _now()
    update: dict = {"decision_reason": body.reason, "decided_by": current_user.uid, "decided_at": now}
    if body.action == "approve":
        try:
            new_status, approvals = engine.apply_approval(claim, current_user.uid, settings.agent_large_claim, now)
        except ValueError as e:
            raise HTTPException(status_code=403, detail=str(e))
        update["approvals"] = approvals
        if new_status != "APPROVED":
            history.append({"at": now, "by": current_user.uid, "from": current, "to": new_status,
                            "reason": f"First approval of a large claim; a second reviewer must approve. {body.reason}"})
            update.update(status=new_status, history=history)
            return firestore_service.update_claim(claim_id, update)
    else:
        update["approvals"] = []          # any hold/reject/investigation restarts the approvals
    history.append({"at": now, "by": current_user.uid, "from": current, "to": new_status, "reason": body.reason})
    update.update(status=new_status, history=history)
    return firestore_service.update_claim(claim_id, update)


class ResolveDisputeRequest(BaseModel):
    outcome: Literal["uphold", "dismiss"]
    note: str = Field(min_length=3, max_length=500)
    # uphold on a PAID claim: the additional amount to pay. Otherwise: the corrected amount (optional).
    amount: Optional[float] = Field(default=None, ge=0)


@router.post("/{claim_id}/dispute/resolve")
async def resolve_dispute(claim_id: str, body: ResolveDisputeRequest, current_user=Depends(require_role(*DECIDE_ROLES))):
    """A person answers the farmer's challenge. Never pays by itself: an upheld challenge goes back to approval."""
    claim = firestore_service.get_claim(claim_id)
    if not claim:
        raise HTTPException(status_code=404, detail="Claim not found")
    policy = firestore_service.get_policy_by_id(claim.get("policy_id") or "")
    if not policy:
        raise HTTPException(status_code=404, detail="Policy not found")
    try:
        update, supplementary = disp.resolve(
            claim, policy, firestore_service.list_claims_by_policy(policy["id"]),
            outcome=body.outcome, note=body.note, amount=body.amount, by_uid=current_user.uid)
    except ValueError as e:
        raise HTTPException(status_code=409, detail=str(e))
    extra = None
    if supplementary:   # create the (idempotent) supplementary claim first so a crash can't lose the payout
        sup_id = supplementary.pop("id")
        extra, _ = firestore_service.create_claim_once(sup_id, supplementary)
    updated = firestore_service.update_claim(claim_id, update)
    return {"claim": updated, "supplementary_claim": extra}
