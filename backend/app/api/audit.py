"""Audit console API (read-only, all roles that can read claims).

Surfaces the full decision timeline across all claims in a single response:
who made every status change, when, and why. Also exposes agent run history
so an auditor can replay what the AI recommended and compare it with what the
insurer actually approved.

CSV export endpoints let auditors pull the full audit log and payment ledger
out of the system for offline analysis or compliance filing.
"""
import csv
import io
from datetime import datetime, timezone
from fastapi import APIRouter, Depends
from fastapi.responses import StreamingResponse
from app.models.user import UserRole
from app.core.deps import require_role
from app.services.firestore_service import firestore_service as fs

router = APIRouter(prefix="/api/audit", tags=["audit"])
READ_ROLES = (UserRole.insurer, UserRole.admin, UserRole.auditor)


def _decisions_rows(claims: list[dict]) -> list[dict]:
    rows = []
    for c in claims:
        for h in c.get("history", []):
            if not (h.get("to") and h.get("by")):
                continue
            rows.append({
                "claim_id": c["id"],
                "farm_id": c.get("farm_id", ""),
                "policy_id": c.get("policy_id", ""),
                "event_id": c.get("event_id", ""),
                "at": h["at"],
                "by": h["by"],
                "from_status": h.get("from") or "",
                "to_status": h["to"],
                "reason": h.get("reason", ""),
                "amount": c.get("recommended_amount", 0),
                "current_claim_status": c.get("status", ""),
                "outcome": c.get("outcome", ""),
                "agent_run_id": c.get("agent_run_id") or "",
            })
    rows.sort(key=lambda d: d["at"], reverse=True)
    return rows


@router.get("/summary")
def summary(current_user=Depends(require_role(*READ_ROLES))):
    """High-level counters: total decisions made, by whom, outcome breakdown."""
    claims = fs.list_claims()
    payments = fs.list_payments()

    decisions = _decisions_rows(claims)

    outcome_counts: dict[str, int] = {}
    for c in claims:
        s = c.get("status", "UNKNOWN")
        outcome_counts[s] = outcome_counts.get(s, 0) + 1

    makers: dict[str, int] = {}
    for d in decisions:
        makers[d["by"]] = makers.get(d["by"], 0) + 1

    total_paid = sum(float(p.get("amount", 0)) for p in payments)

    return {
        "total_claims": len(claims),
        "total_decisions": len(decisions),
        "total_payments": len(payments),
        "total_paid_inr": round(total_paid, 2),
        "outcome_breakdown": outcome_counts,
        "decision_makers": makers,
    }


@router.get("/decisions")
def all_decisions(current_user=Depends(require_role(*READ_ROLES))):
    """Every status-change event across all claims, newest first."""
    return _decisions_rows(fs.list_claims())


@router.get("/decisions/export")
def export_decisions(current_user=Depends(require_role(*READ_ROLES))):
    """Download the full audit log as a CSV file."""
    rows = _decisions_rows(fs.list_claims())
    fields = ["at", "claim_id", "policy_id", "farm_id", "event_id",
              "by", "from_status", "to_status", "amount", "reason",
              "current_claim_status", "outcome", "agent_run_id"]

    buf = io.StringIO()
    writer = csv.DictWriter(buf, fieldnames=fields, extrasaction="ignore")
    writer.writeheader()
    writer.writerows(rows)

    filename = f"audit_log_{datetime.now(timezone.utc).strftime('%Y%m%d_%H%M%S')}.csv"
    return StreamingResponse(
        iter([buf.getvalue()]),
        media_type="text/csv",
        headers={"Content-Disposition": f"attachment; filename={filename}"},
    )


@router.get("/payments/export")
def export_payments(current_user=Depends(require_role(*READ_ROLES))):
    """Download the full payment ledger as a CSV file."""
    payments = fs.list_payments()
    fields = ["id", "created_at", "claim_id", "policy_id", "farm_id",
              "farmer_profile_id", "amount", "currency", "status",
              "transaction_ref", "razorpay_order_id", "mode",
              "destination_holder", "destination_bank", "destination_account",
              "simulated", "engine", "initiated_by"]

    rows = []
    for p in payments:
        dest = p.get("destination") or {}
        rows.append({
            "id": p.get("id", ""),
            "created_at": p.get("created_at", ""),
            "claim_id": p.get("claim_id", ""),
            "policy_id": p.get("policy_id", ""),
            "farm_id": p.get("farm_id", ""),
            "farmer_profile_id": p.get("farmer_profile_id", ""),
            "amount": p.get("amount", ""),
            "currency": p.get("currency", "INR"),
            "status": p.get("status", ""),
            "transaction_ref": p.get("transaction_ref", ""),
            "razorpay_order_id": p.get("razorpay_order_id", ""),
            "mode": p.get("mode", "sim"),
            "destination_holder": dest.get("holder", ""),
            "destination_bank": dest.get("bank_name", ""),
            "destination_account": dest.get("account", ""),
            "simulated": p.get("simulated", True),
            "engine": p.get("engine", ""),
            "initiated_by": p.get("initiated_by", ""),
        })

    buf = io.StringIO()
    writer = csv.DictWriter(buf, fieldnames=fields, extrasaction="ignore")
    writer.writeheader()
    writer.writerows(rows)

    filename = f"payment_ledger_{datetime.now(timezone.utc).strftime('%Y%m%d_%H%M%S')}.csv"
    return StreamingResponse(
        iter([buf.getvalue()]),
        media_type="text/csv",
        headers={"Content-Disposition": f"attachment; filename={filename}"},
    )


@router.get("/claims/{claim_id}")
def claim_detail(claim_id: str, current_user=Depends(require_role(*READ_ROLES))):
    """Full claim record for audit: calculation inputs, all history, agent run id, payment."""
    from fastapi import HTTPException
    claim = fs.get_claim(claim_id)
    if not claim:
        raise HTTPException(status_code=404, detail="Claim not found")
    payment = fs.get_payment(claim_id)
    agent_run = None
    if claim.get("agent_run_id"):
        agent_run = fs.get_agent_run(claim["agent_run_id"])
    return {"claim": claim, "payment": payment, "agent_run": agent_run}


@router.get("/agent-runs")
def agent_runs(current_user=Depends(require_role(*READ_ROLES))):
    """All saved agent investigation runs (most recent 20)."""
    return fs.list_agent_runs()


@router.get("/payments")
def payments(current_user=Depends(require_role(*READ_ROLES))):
    """All payment records with reconciliation summary."""
    from app.services import payments as pay_svc
    all_payments = fs.list_payments()
    all_claims = fs.list_claims()
    recon = pay_svc.reconcile(all_claims, all_payments)
    return {"payments": all_payments, "reconciliation": recon}

