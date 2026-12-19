import { useState } from "react";
import { Link } from "react-router-dom";
import { Citation, RequestRun, decideRun, pendingRequest, resumeRun, sendRequest } from "../../../api/agents";

/**
 * Ask ClaimPilot: type a business request in plain words. The agents plan the steps, call tools
 * (weather, claim engine, document search), check every claim and statement against its sources,
 * and pause for a person before anything becomes a claim.
 *
 * Tour anchors (data-tour): request-box, sample-requests, agent-plan, agent-trace, grounding, citations, approve-button.
 */

const inr = (n: number) => `₹${Math.round(n).toLocaleString("en-IN")}`;

const SAMPLES = [
  "Heavy rain hit Nagpur on 13 Sep 2026. Which insured farms qualify for a payout?",
  "What happens when rainfall crosses Strike 2 under RWBCIS?",
  "A storm dropped 45 mm/hr on our farms. Which farms qualify for a payout?",
  "Within how many days must claims be settled under PMFBY?",
];

const STEP_LABEL: Record<string, string> = {
  intake: "Read request", planner: "Plan", weather: "Fetch weather", storm: "Storm Intelligence",
  sensor: "Sensor Investigation", evidence_expansion: "More sensor evidence", claims: "Claims Resolution",
  grounding: "Grounding checks", compliance: "Compliance & Audit", load_claim: "Load claim",
  retrieve: "Search documents", answer: "Write cited answer", human_gate: "Human approval", finalize: "Finish",
};
const STATUS_BADGE: Record<string, string> = {
  completed: "bg-green-500/15 text-green-700 border-green-200",
  awaiting_human: "bg-amber-500/15 text-amber-700 border-amber-200",
  needs_clarification: "bg-sky-500/15 text-sky-700 border-sky-200",
  out_of_scope: "bg-slate-500/15 text-ink-soft border-line-strong",
  blocked: "bg-red-500/15 text-red-700 border-red-200",
  failed: "bg-red-500/15 text-red-700 border-red-200",
};
const FARM_STATUS: Record<string, string> = {
  ready_for_approval: "Ready for approval", needs_investigation: "Needs investigation", blocked: "Blocked", no_action: "No action",
};
const KIND_ICON: Record<string, string> = {
  tool: "🔧", handoff: "➜", llm: "💬", note: "📝", error: "⚠️", plan: "🗺️", reroute: "↻", retry: "⟳", human: "🧑",
};

function citeLabel(c: Citation) {
  return `${c.title}${c.page ? `, p. ${c.page}` : ""}${c.section ? `, para ${c.section}` : ""}`;
}

export default function AssistantPage() {
  const [text, setText] = useState("");
  const [run, setRun] = useState<RequestRun | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [picked, setPicked] = useState<Set<string>>(new Set());
  const [openCite, setOpenCite] = useState<number | null>(null);
  const [showTrace, setShowTrace] = useState(true);

  async function submit(t = text) {
    const follow = pendingRequest(run);   // answering the agent's question: merge into the pending request
    if (t.trim().length < (follow ? 1 : 3)) return;
    setBusy(true); setError(null); setRun(null); setOpenCite(null);
    try {
      const r = await sendRequest(t.trim(), follow);
      setRun(r);
      setPicked(new Set(r.compliance.farms.filter((f) => f.status === "ready_for_approval").map((f) => f.farm_id)));
    } catch (e) { setError(e instanceof Error ? e.message : "Request failed"); }
    finally { setBusy(false); }
  }

  async function decide() {
    if (!run) return;
    setBusy(true); setError(null);
    try {
      const all = run.compliance.farms.filter((f) => f.status === "ready_for_approval" || f.status === "needs_investigation").map((f) => f.farm_id);
      setRun(await decideRun(run.id, [...picked], all.filter((f) => !picked.has(f)), "Reviewed in Ask ClaimPilot"));
    } catch (e) { setError(e instanceof Error ? e.message : "Decision failed"); }
    finally { setBusy(false); }
  }

  async function resume() {
    if (!run) return;
    setBusy(true); setError(null);
    try { setRun(await resumeRun(run.id)); }
    catch (e) { setError(e instanceof Error ? e.message : "Resume failed"); }
    finally { setBusy(false); }
  }

  const queueable = run?.compliance.farms.filter((f) => f.status === "ready_for_approval" || f.status === "needs_investigation") ?? [];
  const groundingFor = (farmId: string) => run?.grounding.claims.find((g) => g.farm_id === farmId);

  return (
    <div className="max-w-6xl mx-auto px-6 py-10 space-y-6">
      <div>
        <h1 className="text-2xl font-bold text-ink">Ask ClaimPilot</h1>
        <p className="text-ink-muted mt-1 text-sm">
          Ask in plain words. The agents plan the steps, fetch weather, run the claim engine, search the scheme guidelines,
          check every claim and statement against its sources, and wait for you before anything becomes a claim.
        </p>
      </div>

      <div className="rounded-2xl border border-line bg-surface p-4 space-y-3" data-tour="request-box">
        <textarea
          value={text} onChange={(e) => setText(e.target.value)} rows={3} maxLength={2000}
          onKeyDown={(e) => { if (e.key === "Enter" && (e.metaKey || e.ctrlKey)) submit(); }}
          placeholder="e.g. Heavy rain hit Nagpur on 13 Sep 2026. Which insured farms qualify for a payout?"
          className="w-full resize-y rounded-xl border border-line bg-sunken p-3 text-sm text-ink focus:outline-none focus:ring-2 focus:ring-accent/40"
        />
        <div className="flex flex-wrap items-center gap-2 justify-between">
          <div className="flex flex-wrap gap-2" data-tour="sample-requests">
            {SAMPLES.map((s) => (
              <button key={s} onClick={() => { setText(s); submit(s); }} disabled={busy}
                className="text-xs rounded-full border border-line px-3 py-1 text-ink-soft hover:border-accent hover:text-accent disabled:opacity-40">
                {s.length > 60 ? s.slice(0, 58) + "…" : s}
              </button>
            ))}
          </div>
          <button onClick={() => submit()} disabled={busy || text.trim().length < (pendingRequest(run) ? 1 : 3)}
            className="bg-accent text-white text-sm font-semibold px-5 py-2 rounded-full disabled:opacity-40">
            {busy && !run ? "Working…" : "Ask"}
          </button>
        </div>
      </div>

      {error && <p className="rounded-lg bg-red-50 border border-red-200 text-red-700 px-3 py-2 text-sm">{error}</p>}
      {busy && !run && <p className="text-accent text-sm animate-pulse">The agents are reading your request and planning the steps…</p>}

      {run && (
        <div className="grid lg:grid-cols-[1fr_360px] gap-6 items-start">
          <div className="space-y-4 min-w-0">
            {/* status + plan */}
            <div className="rounded-2xl border border-line bg-surface p-4 space-y-3" data-tour="agent-plan">
              <div className="flex flex-wrap items-center gap-2 text-xs">
                <span className={`px-2 py-0.5 rounded-full border ${STATUS_BADGE[run.status] ?? STATUS_BADGE.completed}`}>
                  {run.status.replace(/_/g, " ")}
                </span>
                <span className="px-2 py-0.5 rounded-full border border-line text-ink-soft">intent: {run.request.intent.replace(/_/g, " ")}</span>
                {run.request.district && <span className="px-2 py-0.5 rounded-full border border-line text-ink-soft">{run.request.district}</span>}
                {run.request.date_from && <span className="px-2 py-0.5 rounded-full border border-line text-ink-soft">
                  {run.request.date_from}{run.request.date_to && run.request.date_to !== run.request.date_from ? ` → ${run.request.date_to}` : ""}</span>}
                <span className="px-2 py-0.5 rounded-full border border-line text-ink-soft">
                  {run.llm.used ? `model: ${run.llm.model}` : "deterministic (no model used)"}</span>
                {run.reroutes > 0 && <span className="px-2 py-0.5 rounded-full border border-purple-200 text-purple-700">{run.reroutes} reroute(s)</span>}
                {run.retries > 0 && <span className="px-2 py-0.5 rounded-full border border-purple-200 text-purple-700">{run.retries} retr{run.retries === 1 ? "y" : "ies"}</span>}
                <span className="text-ink-faint">{(run.elapsed_ms / 1000).toFixed(1)} s</span>
              </div>
              {run.plan.length > 0 && (
                <ol className="flex flex-wrap items-center gap-1.5 text-xs">
                  {run.plan.map((s, i) => {
                    const done = run.route.includes(s);
                    return (
                      <li key={s} className="flex items-center gap-1.5">
                        <span className={`px-2 py-1 rounded-lg border ${done ? "border-accent/40 bg-accent/10 text-accent" : "border-line text-ink-faint"}`}>
                          {done ? "✓ " : ""}{STEP_LABEL[s] ?? s}{s === "sensor" && run.route.includes("evidence_expansion") ? " (+ more evidence)" : ""}
                        </span>
                        {i < run.plan.length - 1 && <span className="text-ink-faint">→</span>}
                      </li>
                    );
                  })}
                </ol>
              )}
              {run.weather && (
                <p className="text-xs text-ink-soft">
                  🌧️ {run.weather.source_label}: peak <b>{run.weather.peak_mm_hr} mm/hr</b>
                  {run.weather.estimated_peak && <span className="text-ink-muted"> (estimated: {run.weather.assumption})</span>}
                </p>
              )}
            </div>

            {/* answer */}
            {(run.clarification || run.refusal) && (
              <div className="rounded-2xl border border-sky-200 bg-sky-50 p-4 text-sm text-sky-900">
                {run.clarification ?? run.refusal}
              </div>
            )}
            {run.answer && (
              <div className="rounded-2xl border border-line bg-surface p-4 space-y-3" data-tour="citations">
                <p className="text-ink font-semibold text-sm">Answer</p>
                {run.answer.summary && <p className="text-sm text-ink leading-relaxed">{run.answer.summary}</p>}
                {run.answer.text && (
                  <p className="text-sm text-ink-soft leading-relaxed whitespace-pre-line">
                    {run.answer.text.split(/(\[\d+\])/).map((part, i) => {
                      const m = part.match(/^\[(\d+)\]$/);
                      if (!m) return <span key={i}>{part}</span>;
                      const n = Number(m[1]);
                      return (
                        <button key={i} onClick={() => setOpenCite(openCite === n ? null : n)}
                          className="mx-0.5 align-super text-[10px] font-semibold text-accent hover:underline">[{n}]</button>
                      );
                    })}
                  </p>
                )}
                {run.answer.note && <p className="text-xs text-amber-700">{run.answer.note}</p>}
                {run.answer.unanswerable && <p className="text-xs text-ink-muted">The indexed documents don't answer this, so nothing was made up.</p>}
                {run.citations.length > 0 && (
                  <div className="space-y-1.5">
                    <p className="text-xs text-ink-muted">Sources ({run.answer.source === "llm" ? "model answer, checked against the sources" : "quoted from the documents"})</p>
                    {run.citations.map((c, i) => (
                      <div key={c.chunk_id} className="rounded-lg border border-line">
                        <button onClick={() => setOpenCite(openCite === i + 1 ? null : i + 1)}
                          className="w-full text-left px-3 py-1.5 text-xs text-ink flex justify-between gap-2">
                          <span><b className="text-accent">[{i + 1}]</b> {citeLabel(c)}</span><span className="text-ink-faint">{openCite === i + 1 ? "−" : "+"}</span>
                        </button>
                        {openCite === i + 1 && <p className="px-3 pb-2 text-xs text-ink-soft whitespace-pre-line">{c.text}</p>}
                      </div>
                    ))}
                  </div>
                )}
              </div>
            )}

            {/* claims + approval */}
            {run.compliance.farms.length > 0 && (
              <div className="rounded-2xl border border-line bg-surface p-4 space-y-3">
                <p className="text-ink font-semibold text-sm">Proposed claims</p>
                <div className="space-y-2">
                  {run.compliance.farms.map((f) => {
                    const rec = run.recommendations.find((r) => r.farm_id === f.farm_id);
                    const g = groundingFor(f.farm_id);
                    const canPick = run.approval_status === "awaiting_human" && (f.status === "ready_for_approval" || f.status === "needs_investigation");
                    return (
                      <div key={f.farm_id} className="border-b border-line last:border-0 pb-2 last:pb-0 text-xs">
                        <div className="flex items-center justify-between gap-2">
                          <label className="flex items-center gap-2 text-ink">
                            {canPick && <input type="checkbox" checked={picked.has(f.farm_id)}
                              onChange={(e) => setPicked((p) => { const n = new Set(p); e.target.checked ? n.add(f.farm_id) : n.delete(f.farm_id); return n; })} />}
                            <span className="font-medium">{f.farm}</span>
                            <span className="text-ink-muted">{FARM_STATUS[f.status]}</span>
                          </label>
                          <span className="text-ink-soft">{f.outcome} · {inr(f.amount)}</span>
                        </div>
                        {rec && <p className="text-ink-muted mt-1">{rec.explanation}</p>}
                        {g && !g.passed && <p className="text-red-700 mt-0.5">✗ Grounding: {g.checks.filter((c) => !c.passed).map((c) => c.detail).join("; ")}</p>}
                        {f.flags.map((fl, i) => <p key={i} className="text-amber-700/90 mt-0.5">⚑ {fl}</p>)}
                      </div>
                    );
                  })}
                </div>
                <div data-tour="approve-button" className="pt-1 space-y-1.5">
                  {run.approval_status === "awaiting_human" ? (
                    <>
                      <button onClick={decide} disabled={busy || picked.size === 0}
                        className="w-full bg-accent text-white font-semibold text-sm py-2 rounded-full disabled:opacity-40">
                        {busy ? "Sending…" : `Approve ${picked.size} of ${queueable.length} for the review queue`}
                      </button>
                      <p className="text-[11px] text-ink-faint">The run is paused until you decide. Approved proposals become claims that still need approval in the claims queue; nothing is paid automatically.</p>
                    </>
                  ) : run.approval_status === "decided" ? (
                    <p className="text-xs text-green-700">
                      ✓ {run.queued_claim_ids.length} claim(s) sent to the review queue by you.{" "}
                      <Link to="/insurer/claims" className="underline text-accent">Review and approve →</Link>
                    </p>
                  ) : (
                    <p className="text-xs text-ink-muted">{run.approval_status === "blocked" ? "Blocked: an earlier step failed or a check did not pass." : "Nothing to approve for this request."}</p>
                  )}
                  {run.status === "blocked" && (
                    <button onClick={resume} disabled={busy} className="text-xs text-accent underline disabled:opacity-40">Try to resume this run</button>
                  )}
                </div>
              </div>
            )}
          </div>

          {/* right column: grounding + trace */}
          <div className="space-y-4">
            <div className="rounded-2xl border border-line bg-surface p-4 space-y-2 text-xs" data-tour="grounding">
              <div className="flex items-center justify-between">
                <p className="text-ink font-semibold text-sm">Grounding checks</p>
                <span className={`px-2 py-0.5 rounded-full border ${run.grounding.passed ? "border-green-200 text-green-700 bg-green-500/10" : "border-red-200 text-red-700 bg-red-500/10"}`}>
                  {run.grounding.passed ? "all passed" : "failures found"}
                </span>
              </div>
              {run.grounding.claims.length > 0 && (
                <p className="text-ink-soft">Claims: {run.grounding.claims.filter((c) => c.passed).length} of {run.grounding.claims.length} match their policy, evidence and engine re-calculation ({Math.round(run.grounding.score * 100)}% of checks).</p>
              )}
              {run.grounding.answer.checks.map((c) => (
                <p key={c.name} className={c.passed ? "text-green-700" : "text-red-700"}>{c.passed ? "✓" : "✗"} {c.detail}</p>
              ))}
              {run.grounding.claims.length === 0 && run.grounding.answer.checks.length === 0 && <p className="text-ink-muted">Nothing to check for this request.</p>}
            </div>

            <div className="rounded-2xl border border-line bg-surface p-4 text-xs" data-tour="agent-trace">
              <button onClick={() => setShowTrace((v) => !v)} className="w-full flex justify-between text-ink font-semibold text-sm">
                <span>Trace ({run.trace.length} steps)</span><span className="text-ink-muted">{showTrace ? "−" : "+"}</span>
              </button>
              {showTrace && (
                <ol className="mt-2 space-y-1 max-h-[520px] overflow-y-auto pr-1">
                  {run.trace.map((t) => (
                    <li key={t.n} className={`leading-snug ${t.kind === "error" ? "text-red-700" : t.kind === "reroute" || t.kind === "retry" ? "text-purple-700" : t.kind === "handoff" ? "text-accent" : "text-ink-soft"}`}>
                      <span className="mr-1">{KIND_ICON[t.kind] ?? "•"}</span>
                      <span className="text-ink-faint">{t.agent} ·</span> <b>{t.name}</b> <span className="text-ink-muted">{t.detail}</span>
                      {t.ms != null && <span className="text-ink-faint"> ({t.ms} ms)</span>}
                    </li>
                  ))}
                </ol>
              )}
            </div>
          </div>
        </div>
      )}
    </div>
  );
}
