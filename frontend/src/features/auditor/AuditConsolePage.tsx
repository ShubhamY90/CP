/**
 * Audit Console — read-only view of every claim decision, payment and agent run.
 * Accessible to auditor, insurer and admin roles.
 */
import { useEffect, useState } from "react";
import { Link } from "react-router-dom";
import {
  AuditDecision, AuditSummary, AuditPayments,
  getAuditDecisions, getAuditSummary, getAuditPayments, getAuditAgentRuns,
  exportDecisionsCsv, exportPaymentsCsv,
} from "../../api/audit";
import type { AgentRun } from "../../api/agents";

const inr = (n: number) => `₹${Math.round(n).toLocaleString("en-IN")}`;
const fmt = (iso: string) => new Date(iso).toLocaleString("en-IN", { dateStyle: "medium", timeStyle: "short" });

const STATUS_BADGE: Record<string, string> = {
  AWAITING_APPROVAL: "bg-amber-50 text-amber-700 border-amber-200",
  UNDER_INVESTIGATION: "bg-orange-50 text-orange-700 border-orange-200",
  APPROVED: "bg-blue-50 text-accent border-blue-200",
  PAID: "bg-green-50 text-green-700 border-green-200",
  ON_HOLD: "bg-sunken text-ink-soft border-line-strong",
  REJECTED: "bg-red-50 text-red-700 border-red-200",
  DISPUTED: "bg-purple-50 text-purple-700 border-purple-200",
  CREATED: "bg-sky-50 text-sky-700 border-sky-200",
};

const KIND_ICON: Record<string, string> = { tool: "🔧", handoff: "➜", llm: "💬", note: "📝", error: "⚠️" };

type Tab = "decisions" | "payments" | "agents";

export default function AuditConsolePage() {
  const [tab, setTab] = useState<Tab>("decisions");
  const [summary, setSummary] = useState<AuditSummary | null>(null);
  const [decisions, setDecisions] = useState<AuditDecision[] | null>(null);
  const [payments, setPayments] = useState<AuditPayments | null>(null);
  const [agentRuns, setAgentRuns] = useState<AgentRun[] | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [search, setSearch] = useState("");
  const [statusFilter, setStatusFilter] = useState("ALL");

  useEffect(() => {
    getAuditSummary().then(setSummary).catch(() => undefined);
  }, []);

  useEffect(() => {
    if (tab === "decisions" && !decisions) {
      getAuditDecisions().then(setDecisions).catch((e) => setError(e.message));
    }
    if (tab === "payments" && !payments) {
      getAuditPayments().then(setPayments).catch((e) => setError(e.message));
    }
    if (tab === "agents" && !agentRuns) {
      getAuditAgentRuns().then(setAgentRuns).catch((e) => setError(e.message));
    }
  }, [tab]); // eslint-disable-line react-hooks/exhaustive-deps

  const statuses = ["ALL", "AWAITING_APPROVAL", "APPROVED", "PAID", "REJECTED", "ON_HOLD", "DISPUTED", "UNDER_INVESTIGATION"];

  const filteredDecisions = (decisions ?? []).filter((d) => {
    const matchStatus = statusFilter === "ALL" || d.to_status === statusFilter;
    const q = search.toLowerCase();
    const matchSearch = !q || d.claim_id.toLowerCase().includes(q) || d.farm_id?.toLowerCase().includes(q) ||
      d.event_id?.toLowerCase().includes(q) || d.by.toLowerCase().includes(q) || d.reason.toLowerCase().includes(q);
    return matchStatus && matchSearch;
  });

  return (
    <div className="max-w-6xl mx-auto px-6 py-8 space-y-6">
      {/* Header */}
      <div className="flex items-start justify-between flex-wrap gap-3">
        <div>
          <Link to="/auditor" className="text-sm text-accent hover:underline">← Audit Console</Link>
          <h1 className="text-2xl font-bold text-ink mt-1">Decision Audit Trail</h1>
          <p className="text-sm text-ink-muted">Every claim status change, payment and agent investigation — read-only.</p>
        </div>
      </div>

      {error && (
        <div className="bg-red-50 border border-red-200 text-red-700 rounded-lg px-4 py-3 text-sm">{error}</div>
      )}

      {/* Summary cards */}
      {summary && (
        <div className="grid grid-cols-2 sm:grid-cols-4 gap-3">
          <StatCard label="Total claims" value={summary.total_claims.toString()} />
          <StatCard label="Total decisions" value={summary.total_decisions.toString()} />
          <StatCard label="Payments" value={summary.total_payments.toString()} />
          <StatCard label="Total paid (sim)" value={inr(summary.total_paid_inr)} highlight />
        </div>
      )}

      {summary && (
        <div className="grid sm:grid-cols-2 gap-4">
          <div className="bg-surface border border-line rounded-2xl p-4 space-y-2">
            <p className="text-xs font-semibold uppercase tracking-wide text-ink-faint">Claims by status</p>
            <div className="flex flex-wrap gap-2">
              {Object.entries(summary.outcome_breakdown).map(([s, n]) => (
                <span key={s} className={`text-xs px-2 py-0.5 rounded-full border ${STATUS_BADGE[s] ?? "border-line text-ink-soft"}`}>
                  {s.replace(/_/g, " ")} · {n}
                </span>
              ))}
            </div>
          </div>
          <div className="bg-surface border border-line rounded-2xl p-4 space-y-2">
            <p className="text-xs font-semibold uppercase tracking-wide text-ink-faint">Decision makers</p>
            <div className="space-y-1">
              {Object.entries(summary.decision_makers).map(([uid, count]) => (
                <div key={uid} className="flex justify-between text-xs text-ink-soft">
                  <span className="font-mono truncate max-w-[200px]">{uid}</span>
                  <span>{count} action{count !== 1 ? "s" : ""}</span>
                </div>
              ))}
            </div>
          </div>
        </div>
      )}

      {/* Tabs */}
      <div className="flex gap-2 border-b border-line">
        {(["decisions", "payments", "agents"] as Tab[]).map((t) => (
          <button key={t} onClick={() => setTab(t)}
            className={`pb-2 px-1 text-sm font-medium capitalize border-b-2 transition ${tab === t ? "border-accent text-accent" : "border-transparent text-ink-muted hover:text-ink"}`}>
            {t === "agents" ? "Agent runs" : t.charAt(0).toUpperCase() + t.slice(1)}
          </button>
        ))}
      </div>

      {/* Decisions tab */}
      {tab === "decisions" && (
        <div className="space-y-3">
          <div className="flex flex-wrap gap-2 items-center justify-between">
            <div className="flex flex-wrap gap-2 flex-1">
              <input
                value={search} onChange={(e) => setSearch(e.target.value)} placeholder="Search claim ID, farm, event, actor, reason…"
                className="flex-1 min-w-[200px] bg-paper border border-line rounded-lg px-3 py-1.5 text-sm text-ink placeholder-gray-400"
              />
              <select value={statusFilter} onChange={(e) => setStatusFilter(e.target.value)}
                className="bg-paper border border-line rounded-lg px-3 py-1.5 text-sm text-ink">
                {statuses.map((s) => <option key={s} value={s}>{s === "ALL" ? "All transitions" : s.replace(/_/g, " ")}</option>)}
              </select>
            </div>
            <button onClick={exportDecisionsCsv}
              className="flex items-center gap-1.5 px-3 py-1.5 rounded-lg border border-line bg-surface text-sm font-medium text-ink-soft hover:text-ink hover:border-accent transition shrink-0">
              ⬇ Export CSV
            </button>
          </div>

          {!decisions && <p className="text-ink-muted text-sm">Loading…</p>}
          {decisions && filteredDecisions.length === 0 && (
            <p className="text-ink-muted text-sm">No decisions match this filter.</p>
          )}

          <div className="space-y-2">
            {filteredDecisions.map((d, i) => (
              <DecisionRow key={i} d={d} />
            ))}
          </div>
        </div>
      )}

      {/* Payments tab */}
      {tab === "payments" && (
        <div className="space-y-4">
          {!payments && <p className="text-ink-muted text-sm">Loading…</p>}
          {payments && (
            <>
              <div className="flex items-center justify-between flex-wrap gap-2">
                <div className={`flex items-center gap-2 text-sm px-4 py-2 rounded-lg border flex-1 ${payments.reconciliation.balanced
                  ? "bg-green-50 text-green-700 border-green-200" : "bg-red-50 text-red-700 border-red-200"}`}>
                  <span>{payments.reconciliation.balanced ? "✓ Payments reconcile" : `⚠ ${payments.reconciliation.issues.length} issue(s)`}</span>
                  <span className="text-xs opacity-70">
                    {payments.reconciliation.paid_claims} paid claims · {payments.reconciliation.payments} payment records · {inr(payments.reconciliation.total_paid)} total
                  </span>
                </div>
                <button onClick={exportPaymentsCsv}
                  className="flex items-center gap-1.5 px-3 py-1.5 rounded-lg border border-line bg-surface text-sm font-medium text-ink-soft hover:text-ink hover:border-accent transition shrink-0">
                  ⬇ Export CSV
                </button>
              </div>
              {payments.reconciliation.issues.map((issue, i) => (
                <p key={i} className="text-xs text-red-700">• {issue}</p>
              ))}
              <div className="space-y-2">
                {payments.payments.map((p) => (
                  <div key={p.id} className="bg-surface border border-line rounded-xl p-4 text-sm">
                    <div className="flex items-center justify-between flex-wrap gap-2">
                      <div>
                        <span className="font-semibold text-ink">{inr(p.amount)}</span>
                        <span className="text-ink-faint ml-2 font-mono text-xs">{p.transaction_ref}</span>
                      </div>
                      <span className="text-xs text-green-700 bg-green-50 border border-green-200 px-2 py-0.5 rounded-full">
                        {p.status} {p.simulated ? "· simulated" : ""}
                      </span>
                    </div>
                    <div className="mt-1 text-xs text-ink-muted space-y-0.5">
                      <p>Claim <span className="font-mono">{p.claim_id}</span> · Policy <span className="font-mono">{p.policy_id}</span></p>
                      <p>To: {p.destination.holder ?? "—"} · {p.destination.bank_name ?? "—"} · {p.destination.account ?? "—"}</p>
                      <p>{fmt(p.created_at)}</p>
                    </div>
                  </div>
                ))}
                {payments.payments.length === 0 && <p className="text-ink-muted text-sm">No payments yet.</p>}
              </div>
            </>
          )}
        </div>
      )}

      {/* Agent runs tab */}
      {tab === "agents" && (
        <div className="space-y-3">
          {!agentRuns && <p className="text-ink-muted text-sm">Loading…</p>}
          {agentRuns && agentRuns.length === 0 && (
            <p className="text-ink-muted text-sm">No agent investigations saved yet. Run one from the Command Centre.</p>
          )}
          {agentRuns?.map((run) => <AgentRunRow key={run.id} run={run} />)}
        </div>
      )}
    </div>
  );
}

function StatCard({ label, value, highlight }: { label: string; value: string; highlight?: boolean }) {
  return (
    <div className={`rounded-2xl border p-4 space-y-1 ${highlight ? "bg-accent/5 border-accent/20" : "bg-surface border-line"}`}>
      <p className="text-xs text-ink-faint uppercase tracking-wide">{label}</p>
      <p className={`text-xl font-bold ${highlight ? "text-accent" : "text-ink"}`}>{value}</p>
    </div>
  );
}

function DecisionRow({ d }: { d: AuditDecision }) {
  const [open, setOpen] = useState(false);
  const toStyle = STATUS_BADGE[d.to_status] ?? "border-line text-ink-soft";

  return (
    <div className="bg-surface border border-line rounded-xl px-4 py-3 text-sm space-y-1">
      <div className="flex items-center gap-2 flex-wrap">
        <span className="text-ink-faint text-xs">{fmt(d.at)}</span>
        {d.from_status && (
          <>
            <span className={`text-xs px-2 py-0.5 rounded-full border ${STATUS_BADGE[d.from_status] ?? "border-line text-ink-soft"}`}>
              {d.from_status.replace(/_/g, " ")}
            </span>
            <span className="text-ink-faint">→</span>
          </>
        )}
        <span className={`text-xs px-2 py-0.5 rounded-full border ${toStyle}`}>
          {d.to_status.replace(/_/g, " ")}
        </span>
        {d.amount > 0 && <span className="text-ink font-semibold">{inr(d.amount)}</span>}
      </div>
      <div className="flex items-center gap-4 text-xs text-ink-muted">
        <span>Actor: <span className="font-mono text-ink-soft">{d.by}</span></span>
        <span>Claim: <span className="font-mono text-ink-soft">{d.claim_id}</span></span>
        {d.event_id && <span>Event: <span className="font-mono text-ink-soft">{d.event_id}</span></span>}
      </div>
      {d.reason && (
        <button onClick={() => setOpen((v) => !v)} className="text-xs text-accent hover:underline">
          {open ? "Hide" : "Show"} reason
        </button>
      )}
      {open && d.reason && (
        <p className="text-xs text-ink-soft bg-paper border border-line rounded-lg px-3 py-2">{d.reason}</p>
      )}
      {d.agent_run_id && (
        <p className="text-xs text-ink-faint">Agent run: <span className="font-mono">{d.agent_run_id}</span></p>
      )}
    </div>
  );
}

function AgentRunRow({ run }: { run: AgentRun }) {
  const [open, setOpen] = useState(false);
  const statusCls = {
    awaiting_human: "bg-amber-50 text-amber-700 border-amber-200",
    blocked: "bg-red-50 text-red-700 border-red-200",
    no_claims: "bg-sunken text-ink-soft border-line-strong",
  }[run.approval_status] ?? "border-line text-ink-soft";

  return (
    <div className="bg-surface border border-line rounded-xl p-4 space-y-2 text-sm">
      <div className="flex items-start justify-between flex-wrap gap-2">
        <div>
          <span className="font-mono text-xs text-ink-soft">{run.id}</span>
          <p className="text-xs text-ink-faint mt-0.5">{fmt(run.created_at)} · {run.elapsed_ms} ms</p>
        </div>
        <div className="flex items-center gap-2">
          <span className={`text-xs px-2 py-0.5 rounded-full border ${statusCls}`}>
            {run.approval_status.replace(/_/g, " ")}
          </span>
          <span className={`text-xs px-2 py-0.5 rounded-full border ${run.llm.used ? "border-purple-200 text-purple-700 bg-purple-50" : "border-line text-ink-soft"}`}>
            {run.llm.used ? `LLM: ${run.llm.model}` : "templated text"}
          </span>
        </div>
      </div>

      <div className="flex gap-4 text-xs text-ink-muted">
        <span>Event: <span className="font-mono text-ink-soft">{run.event_id}</span></span>
        <span>{run.compliance.needs_human} claim{run.compliance.needs_human !== 1 ? "s" : ""} to review</span>
        {run.compliance.total_amount > 0 && <span>Total: {inr(run.compliance.total_amount)}</span>}
        {run.errors.length > 0 && <span className="text-red-700">{run.errors.length} error(s)</span>}
      </div>

      {/* Agent summaries (always visible) */}
      <div className="space-y-1">
        {run.agents.map((a) => (
          <div key={a.name} className="flex gap-2 text-xs">
            <span className="text-accent font-semibold shrink-0">{a.name}:</span>
            <span className="text-ink-soft">{a.summary}</span>
          </div>
        ))}
      </div>

      <button onClick={() => setOpen((v) => !v)} className="text-xs text-accent hover:underline">
        {open ? "Hide" : "Show"} full trace ({run.trace.length} steps)
      </button>

      {open && (
        <ol className="mt-1 space-y-0.5 text-xs">
          {run.trace.map((t) => (
            <li key={t.n} className={`leading-snug ${t.kind === "handoff" ? "text-accent" : t.kind === "error" ? "text-red-700" : "text-ink-soft"}`}>
              <span className="mr-1">{KIND_ICON[t.kind]}</span>
              <span className="text-ink-faint">{t.agent.split(" ")[0]} ·</span> <b>{t.name}</b>{" "}
              <span className="text-ink-muted">{t.detail}</span>
              {t.ms != null && <span className="text-ink-faint"> ({t.ms} ms)</span>}
            </li>
          ))}
        </ol>
      )}

      {run.queued_claim_ids.length > 0 && (
        <p className="text-xs text-green-700">
          {run.queued_claim_ids.length} claim(s) queued from this run
        </p>
      )}
    </div>
  );
}
