import { apiFetch } from "./client";
import type { AgentRun } from "./agents";
import type { Claim, Payment } from "./claims";

export interface AuditDecision {
  claim_id: string;
  farm_id: string;
  policy_id: string;
  event_id: string;
  at: string;
  by: string;
  from_status: string | null;
  to_status: string;
  reason: string;
  amount: number;
  current_claim_status: string;
  outcome: string;
  agent_run_id?: string;
}

export interface AuditSummary {
  total_claims: number;
  total_decisions: number;
  total_payments: number;
  total_paid_inr: number;
  outcome_breakdown: Record<string, number>;
  decision_makers: Record<string, number>;
}

export interface AuditClaimDetail {
  claim: Claim;
  payment: Payment | null;
  agent_run: AgentRun | null;
}

export interface AuditPayments {
  payments: Payment[];
  reconciliation: {
    paid_claims: number;
    payments: number;
    total_paid: number;
    total_paid_claims_amount: number;
    balanced: boolean;
    issues: string[];
  };
}

export const getAuditSummary = () => apiFetch<AuditSummary>("/audit/summary");
export const getAuditDecisions = () => apiFetch<AuditDecision[]>("/audit/decisions");
export const getAuditClaim = (id: string) => apiFetch<AuditClaimDetail>(`/audit/claims/${id}`);
export const getAuditAgentRuns = () => apiFetch<AgentRun[]>("/audit/agent-runs");
export const getAuditPayments = () => apiFetch<AuditPayments>("/audit/payments");

// ── CSV exports (trigger browser download) ───────────────────────────────────

function downloadCsv(url: string, filename: string) {
  const token = localStorage.getItem("pt_token");
  fetch(url, { headers: token ? { Authorization: `Bearer ${token}` } : {} })
    .then((r) => r.blob())
    .then((blob) => {
      const a = document.createElement("a");
      a.href = URL.createObjectURL(blob);
      a.download = filename;
      a.click();
      URL.revokeObjectURL(a.href);
    });
}

const BASE = `${import.meta.env.VITE_API_URL ?? ""}/api`;
export const exportDecisionsCsv = () => downloadCsv(`${BASE}/audit/decisions/export`, "audit_log.csv");
export const exportPaymentsCsv  = () => downloadCsv(`${BASE}/audit/payments/export`,  "payment_ledger.csv");
