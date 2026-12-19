import { apiFetch } from "./client";
import type { CCRequest } from "./command";

export interface AgentTraceStep {
  n: number; at: string; agent: string; kind: "tool" | "handoff" | "llm" | "note" | "error";
  name: string; detail: string; ms: number | null;
}
export interface AgentSummary { name: string; summary: string; concerns: string[]; source: "llm" | "fallback" | "error" }
export interface AgentFarmCheck {
  farm_id: string; farm: string; policy_id: string; outcome: "PAY" | "ADVANCE" | "HOLD" | "NONE"; amount: number;
  status: "ready_for_approval" | "needs_investigation" | "blocked" | "no_action";
  checks: Record<string, boolean>; flags: string[];
}
export interface AgentRecommendation {
  farm_id: string; farm: string; farmer: string; policy_number: string; outcome: string; amount: number;
  evidence: "verified" | "uncertain" | "insufficient"; explanation: string;
}
export interface AgentRun {
  id: string; created_at: string; event_id: string; saved?: boolean;
  approval_status: "awaiting_human" | "blocked" | "no_claims";
  agents: AgentSummary[]; trace: AgentTraceStep[]; errors: string[];
  recommendations: AgentRecommendation[];
  compliance: { farms: AgentFarmCheck[]; total_amount: number; needs_human: number; budget: number };
  llm: { configured: boolean; model: string; used: boolean };
  elapsed_ms: number; queued_claim_ids: string[];
}
export interface QueuedClaim { claim_id: string; farm: string; created: boolean; status: string; amount: number }

export const runAgents = (b: CCRequest) => apiFetch<AgentRun>("/agents/run", { method: "POST", body: b });
export const queueAgentClaims = (runId: string) =>
  apiFetch<{ queued: QueuedClaim[] }>(`/agents/runs/${runId}/queue-claims`, { method: "POST" });

// ── Request agent (free-text business requests) ─────────────────────────────

export interface ParsedRequest {
  text: string; intent: "investigate_event" | "explain_claim" | "policy_question" | "portfolio_exposure" | "out_of_scope";
  district: string | null; date_from: string | null; date_to: string | null; policy_ids: string[]; farm_ids: string[];
  claim_id: string | null; rainfall_mm_hr: number | null; question: string; missing_fields: string[];
  clarification: string | null; refusal: string | null; confidence: number; parser: string;
}
export interface Citation { chunk_id: string; doc_id: string; title: string; page: number | null; section: string | null; source: string; text: string }
export interface GroundingCheck { name: string; passed: boolean; detail: string }
export interface ClaimGrounding { farm_id: string; farm: string; passed: boolean; checks: GroundingCheck[] }
export interface RequestTraceStep extends Omit<AgentTraceStep, "kind"> {
  kind: AgentTraceStep["kind"] | "plan" | "reroute" | "retry" | "human";
}
export interface RequestRun extends Omit<AgentRun, "approval_status" | "trace"> {
  status: "completed" | "needs_clarification" | "out_of_scope" | "awaiting_human" | "blocked" | "failed";
  approval_status: "awaiting_human" | "blocked" | "no_claims" | "decided" | "not_applicable";
  request: ParsedRequest; plan: string[]; route: string[];
  weather: { source: string; source_label: string; peak_mm_hr: number; estimated_peak?: boolean; assumption?: string; daily_mm?: Record<string, number> } | null;
  answer: { summary?: string; text: string; citations: string[]; unanswerable: boolean; source: string; checks: GroundingCheck[] } | null;
  citations: Citation[];
  grounding: { score: number; passed: boolean; claims: ClaimGrounding[]; answer: { passed: boolean; checks: GroundingCheck[] } };
  trace: RequestTraceStep[]; reroutes: number; retries: number;
  clarification: string | null; refusal: string | null;
  decision: { approve: string[]; reject: string[]; by: string; reason: string | null; at: string } | null;
  queued: QueuedClaim[];
}

export const sendRequest = (text: string) => apiFetch<RequestRun>("/agents/request", { method: "POST", body: { text } });
export const decideRun = (runId: string, approve: string[], reject: string[], reason?: string) =>
  apiFetch<RequestRun>(`/agents/runs/${runId}/decision`, { method: "POST", body: { approve, reject, reason } });
export const resumeRun = (runId: string) => apiFetch<RequestRun>(`/agents/runs/${runId}/resume`, { method: "POST" });

/** Chat bubble: staff get the full request agent; farmers and auditors get cited scheme answers only. */
export const askClaimPilot = (text: string) => apiFetch<RequestRun>("/agents/ask", { method: "POST", body: { text } });
