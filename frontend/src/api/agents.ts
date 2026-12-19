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
  answer: { summary?: string; text: string; citations: string[]; unanswerable: boolean; source: string; checks: GroundingCheck[]; note?: string } | null;
  citations: Citation[];
  grounding: { score: number; passed: boolean; claims: ClaimGrounding[]; answer: { passed: boolean; checks: GroundingCheck[] } };
  trace: RequestTraceStep[]; reroutes: number; retries: number;
  clarification: string | null; refusal: string | null;
  decision: { approve: string[]; reject: string[]; by: string; reason: string | null; at: string } | null;
  queued: QueuedClaim[];
  actions?: SiteAction[];
}

/** Something the chat can do on the site. Read actions only change what you see; write actions need Confirm. */
export interface SiteAction {
  tool: string; kind: "read" | "write"; label: string; args: Record<string, unknown>;
  path?: string; auto: boolean; confirm?: string;
}
export interface ActionResult { ok: boolean; tool: string; message: string; path?: string }

/** followUpTo: the request a clarifying question was about. The server merges the reply ("nagpur") into it. */
export const sendRequest = (text: string, followUpTo?: string | null) =>
  apiFetch<RequestRun>("/agents/request", { method: "POST", body: { text, follow_up_to: followUpTo ?? null } });
/** The request to merge the next reply into, when this run stopped to ask a question. */
export const pendingRequest = (run: RequestRun | null): string | null =>
  run?.status === "needs_clarification" ? run.request?.text ?? null : null;
export const decideRun = (runId: string, approve: string[], reject: string[], reason?: string) =>
  apiFetch<RequestRun>(`/agents/runs/${runId}/decision`, { method: "POST", body: { approve, reject, reason } });
export const resumeRun = (runId: string) => apiFetch<RequestRun>(`/agents/runs/${runId}/resume`, { method: "POST" });

/** Chat bubble: staff get the full request agent; farmers and auditors get cited scheme answers only. */
export const askClaimPilot = (text: string, followUpTo?: string | null) =>
  apiFetch<RequestRun>("/agents/ask", { method: "POST", body: { text, follow_up_to: followUpTo ?? null } });

/** Run a write action after the person pressed Confirm in the chat. The server re-checks role and claim state. */
export const executeAction = (a: SiteAction) =>
  apiFetch<ActionResult>("/agents/actions/execute", { method: "POST", body: { tool: a.tool, args: a.args, confirmed: true } });

// ── Live view (server-sent events from the LangGraph run) ───────────────────

export interface LiveNodeData {
  plan?: string[];
  request?: { intent: string; district: string | null; date_from: string | null; confidence: number; parser: string };
  weather?: { source: string; source_label: string; peak_mm_hr: number; total_mm?: number };
  affected_farm_ids?: string[]; farms_total?: number;
  verdicts?: Record<string, string>;
  proposals?: { farm_id: string; farm: string; outcome: string; amount: number }[];
  grounding?: { score: number; passed: boolean };
  compliance?: { total_amount: number; needs_human: number; farms: Record<string, string> };
}
export type LiveEvent =
  | { type: "run"; run_id: string; phase: "start" }
  | { type: "node"; node: string; phase: "start" | "end" | "error" | "paused"; agent: string | null; ms?: number; summary?: string | null; data?: LiveNodeData }
  | { type: "step"; step: RequestTraceStep }
  | { type: "result"; run: RequestRun }
  | { type: "error"; detail: string };

/** POST /agents/request/stream: calls onEvent for every node and tool call as the agents work. */
export async function streamRequest(text: string, onEvent: (e: LiveEvent) => void, signal?: AbortSignal,
                                    followUpTo?: string | null): Promise<void> {
  const token = localStorage.getItem("pt_token");
  const res = await fetch(`${import.meta.env.VITE_API_URL ?? ""}/api/agents/request/stream`, {
    method: "POST", signal,
    headers: { "Content-Type": "application/json", Accept: "text/event-stream", ...(token ? { Authorization: `Bearer ${token}` } : {}) },
    body: JSON.stringify({ text, follow_up_to: followUpTo ?? null }),
  });
  if (!res.ok || !res.body) {
    const err = await res.json().catch(() => ({ detail: res.statusText }));
    throw new Error(err.detail ?? "The live run could not start");
  }
  const reader = res.body.getReader();
  const dec = new TextDecoder();
  let buf = "";
  for (;;) {
    const { value, done } = await reader.read();
    if (done) break;
    buf += dec.decode(value, { stream: true });
    let i: number;
    while ((i = buf.indexOf("\n\n")) >= 0) {
      const chunk = buf.slice(0, i); buf = buf.slice(i + 2);
      for (const line of chunk.split("\n")) if (line.startsWith("data: ")) onEvent(JSON.parse(line.slice(6)) as LiveEvent);
    }
  }
}
