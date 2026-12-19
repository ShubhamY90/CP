import { useEffect, useState } from "react";
import { Link } from "react-router-dom";
import { useAuth } from "../../hooks/useAuth";
import { getAuditSummary, AuditSummary } from "../../api/audit";
import { getClaimStats, ClaimStats } from "../../api/claims";

const inr = (n: number) => `₹${Math.round(n).toLocaleString("en-IN")}`;

const INSURER_CARDS = [
  { icon: "👥", title: "Farmer Registry", desc: "Search and inspect registered farmers", to: "/insurer/farmers" },
  { icon: "📄", title: "Policy Management", desc: "Issue, edit and track parametric policies", to: "/insurer/policies" },
  { icon: "🛰️", title: "Command Centre", desc: "Live 3D risk map and storm simulation", to: "/insurer/command" },
  { icon: "✅", title: "Claims & Payments", desc: "Approve, hold and run simulated payments", to: "/insurer/claims" },
  { icon: "📐", title: "Basis Risk", desc: "Index vs actual loss indicators", to: "/insurer/basis-risk" },
  { icon: "⏪", title: "Replay", desc: "Real IMD data replayed under RWBCIS rules", to: "/insurer/replay" },
];

const TILES = ["bg-yellow-100", "bg-violet-100", "bg-orange-100", "bg-sky-100", "bg-rose-100", "bg-emerald-100"];

export default function AdminDashboard() {
  const { user } = useAuth();
  const [auditSummary, setAuditSummary] = useState<AuditSummary | null>(null);
  const [claimStats, setClaimStats] = useState<ClaimStats | null>(null);

  useEffect(() => {
    getAuditSummary().then(setAuditSummary).catch(() => undefined);
    getClaimStats().then(setClaimStats).catch(() => undefined);
  }, []);

  return (
    <div className="max-w-6xl mx-auto px-6 py-10 space-y-10">
      <div>
        <h1 className="text-3xl font-bold text-ink">Admin Panel ⚙️</h1>
        <p className="text-ink-muted mt-1">
          {user?.full_name ?? user?.email} ·{" "}
          <span className="uppercase text-accent font-semibold">{user?.role}</span>
        </p>
      </div>

      {/* Live platform stats */}
      {(auditSummary || claimStats) && (
        <div className="space-y-3">
          <h2 className="text-[11px] font-semibold uppercase tracking-[0.3em] text-ink-faint">Platform snapshot</h2>
          <div className="grid grid-cols-2 sm:grid-cols-4 gap-3">
            {auditSummary && (
              <>
                <StatCard label="Total claims" value={auditSummary.total_claims.toString()} />
                <StatCard label="Total decisions" value={auditSummary.total_decisions.toString()} />
                <StatCard label="Payments (sim)" value={auditSummary.total_payments.toString()} />
                <StatCard label="Paid (sim)" value={inr(auditSummary.total_paid_inr)} highlight />
              </>
            )}
          </div>
          {claimStats && (
            <div className="grid grid-cols-2 sm:grid-cols-4 gap-3">
              <StatCard label="Awaiting approval" value={claimStats.awaiting_approval.toString()} sub={inr(claimStats.amount_awaiting_approval)} />
              <StatCard label="Under investigation" value={claimStats.under_investigation.toString()} />
              <StatCard label="Approved unpaid" value={claimStats.approved.toString()} sub={inr(claimStats.amount_approved_unpaid)} />
              <StatCard label="Disputed" value={(claimStats.disputed ?? 0).toString()} />
            </div>
          )}
        </div>
      )}

      {/* Quick actions */}
      <div className="space-y-3">
        <h2 className="text-[11px] font-semibold uppercase tracking-[0.3em] text-ink-faint">Quick access</h2>
        <div className="grid sm:grid-cols-2 gap-3">
          <Link
            to="/auditor/audit"
            className="flex items-center gap-4 bg-accent/5 border border-accent/30 hover:border-accent hover:-translate-y-0.5 rounded-2xl p-5 transition-all group"
          >
            <span className="text-2xl">🔎</span>
            <div>
              <p className="font-semibold text-ink group-hover:text-accent transition-colors">Audit Trail</p>
              <p className="text-xs text-ink-muted">Full decision timeline with actor and reason</p>
            </div>
            <span className="ml-auto text-accent">→</span>
          </Link>
          <Link
            to="/auditor"
            className="flex items-center gap-4 bg-surface border border-line hover:border-accent hover:-translate-y-0.5 rounded-2xl p-5 transition-all group"
          >
            <span className="text-2xl">📋</span>
            <div>
              <p className="font-semibold text-ink group-hover:text-accent transition-colors">Audit Console</p>
              <p className="text-xs text-ink-muted">All auditor views</p>
            </div>
            <span className="ml-auto text-accent">→</span>
          </Link>
        </div>
      </div>

      {/* Full operations */}
      <div className="space-y-3">
        <h2 className="text-[11px] font-semibold uppercase tracking-[0.3em] text-ink-faint">Operations</h2>
        <div className="grid sm:grid-cols-2 lg:grid-cols-3 gap-4">
          {INSURER_CARDS.map((c, i) => (
            <Link
              key={c.title} to={c.to}
              className="bg-surface shadow-card border border-line hover:border-accent/40 hover:-translate-y-1 hover:shadow-lift rounded-[2rem] p-6 space-y-3 transition-all duration-300 block group"
            >
              <span className={`grid place-items-center h-14 w-14 rounded-2xl text-2xl shadow-sm group-hover:scale-105 transition-transform ${TILES[i % TILES.length]}`}>{c.icon}</span>
              <h3 className="font-semibold text-ink group-hover:text-accent transition-colors">{c.title}</h3>
              <p className="text-sm text-ink-muted">{c.desc}</p>
            </Link>
          ))}
        </div>
      </div>

      {auditSummary && Object.keys(auditSummary.decision_makers).length > 0 && (
        <div className="bg-surface border border-line rounded-2xl p-5 space-y-3">
          <h2 className="text-[11px] font-semibold uppercase tracking-[0.3em] text-ink-faint">Decision activity by user</h2>
          <div className="space-y-1">
            {Object.entries(auditSummary.decision_makers)
              .sort(([, a], [, b]) => b - a)
              .map(([uid, count]) => (
                <div key={uid} className="flex items-center gap-3 text-sm">
                  <span className="font-mono text-xs text-ink-soft truncate max-w-[260px]">{uid}</span>
                  <div className="flex-1 bg-paper rounded-full h-2 overflow-hidden">
                    <div
                      className="bg-accent h-2 rounded-full"
                      style={{ width: `${Math.min(100, (count / (auditSummary.total_decisions || 1)) * 100)}%` }}
                    />
                  </div>
                  <span className="text-ink-muted text-xs shrink-0">{count}</span>
                </div>
              ))}
          </div>
        </div>
      )}
    </div>
  );
}

function StatCard({ label, value, sub, highlight }: { label: string; value: string; sub?: string; highlight?: boolean }) {
  return (
    <div className={`rounded-2xl border p-4 space-y-1 ${highlight ? "bg-accent/5 border-accent/20" : "bg-surface border-line"}`}>
      <p className="text-xs text-ink-faint uppercase tracking-wide">{label}</p>
      <p className={`text-xl font-bold ${highlight ? "text-accent" : "text-ink"}`}>{value}</p>
      {sub && <p className="text-xs text-ink-muted">{sub}</p>}
    </div>
  );
}
