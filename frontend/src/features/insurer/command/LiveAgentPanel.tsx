/**
 * Live agents in the Command Centre: type a request, watch each agent work as the backend streams the
 * LangGraph run (POST /api/agents/request/stream), see affected farms light up on the map, then read the
 * cited answer and confirm the human gate. Confirming only sends proposals to the claims queue, where a
 * reviewer still has to approve each one (two reviewers for a large claim). Nothing here pays.
 *
 * Events are real and arrive in order; they are shown at a readable pace (one every ~140 ms) because a
 * local run can finish in two seconds.
 */
import { useEffect, useRef, useState } from "react";
import { useNavigate } from "react-router-dom";
import { executeAction, pendingRequest, streamRequest, type LiveEvent, type RequestRun, type RequestTraceStep, type SiteAction } from "../../../api/agents";

export interface LiveHighlights { affected: string[]; proposed: string[]; checked: string[] }

const CARDS = [
  { name: "Intake", icon: "📝", nodes: ["intake"], what: "Reads the request" },
  { name: "Planner", icon: "🧭", nodes: ["planner", "finalize"], what: "Writes the plan, routes each step" },
  { name: "Storm Intelligence", icon: "⛈️", nodes: ["weather", "storm"], what: "Weather APIs, affected farms" },
  { name: "Sensor Investigation", icon: "📡", nodes: ["sensor", "evidence_expansion"], what: "Gauge trust, evidence" },
  { name: "Claims Resolution", icon: "₹", nodes: ["claims", "load_claim"], what: "Claim engine amounts" },
  { name: "Compliance & Audit", icon: "⚖️", nodes: ["grounding", "compliance"], what: "Hallucination + rule checks" },
  { name: "Knowledge", icon: "📚", nodes: ["retrieve", "answer"], what: "Retrieves and cites the rules" },
  { name: "Human gate", icon: "✋", nodes: ["human_gate"], what: "Waits for a person" },
] as const;
const NODE_CARD: Record<string, string> = Object.fromEntries(CARDS.flatMap((c) => c.nodes.map((n) => [n, c.name])));
type Status = "idle" | "working" | "done" | "retrying" | "error" | "paused";
interface Card { status: Status; last: string; steps: number; ms: number }
const fresh = (): Record<string, Card> => Object.fromEntries(CARDS.map((c) => [c.name, { status: "idle", last: "", steps: 0, ms: 0 }]));

const SAMPLES = [
  "Heavy rain hit Nagpur today. Which insured farms qualify for a payout?",
  "What happens when rainfall crosses Strike 2 under RWBCIS?",
  "If a 60 mm/hr storm hit our farms, what would our exposure be?",
];
const PACE_MS = 140;
const inr = (n: number) => `₹${Math.round(n).toLocaleString("en-IN")}`;

const STATUS_STYLE: Record<Status, string> = {
  idle: "border-line opacity-50",
  working: "border-accent bg-accent-soft shadow-[0_0_0_3px_rgba(20,184,166,0.15)]",
  done: "border-green-300 bg-green-50/60",
  retrying: "border-amber-300 bg-amber-50",
  error: "border-red-300 bg-red-50",
  paused: "border-amber-400 bg-amber-50 shadow-[0_0_0_3px_rgba(245,158,11,0.18)]",
};
const STATUS_TEXT: Record<Status, string> = { idle: "waiting", working: "working…", done: "done", retrying: "retrying", error: "failed", paused: "your turn" };

export default function LiveAgentPanel({ onHighlight, onClose }: {
  onHighlight: (h: LiveHighlights) => void; onClose: () => void;
}) {
  const navigate = useNavigate();
  const [text, setText] = useState("");
  const [asked, setAsked] = useState<string | null>(null);
  const [running, setRunning] = useState(false);
  const [cards, setCards] = useState(fresh);
  const [log, setLog] = useState<RequestTraceStep[]>([]);
  const [plan, setPlan] = useState<string[]>([]);
  const [done, setDone] = useState<Set<string>>(new Set());
  const [run, setRun] = useState<RequestRun | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [gate, setGate] = useState<"open" | "running" | "done" | "cancelled">("open");
  const [gateMsg, setGateMsg] = useState<string | null>(null);
  const queue = useRef<LiveEvent[]>([]);
  const timer = useRef<number | null>(null);
  const abort = useRef<AbortController | null>(null);
  const hl = useRef<LiveHighlights>({ affected: [], proposed: [], checked: [] });
  const end = useRef<HTMLDivElement>(null);
  useEffect(() => { end.current?.scrollIntoView({ behavior: "smooth", block: "end" }); }, [run, gate, error]);

  useEffect(() => () => { abort.current?.abort(); if (timer.current) window.clearInterval(timer.current); onHighlight({ affected: [], proposed: [], checked: [] }); }, []); // eslint-disable-line react-hooks/exhaustive-deps

  function setCard(name: string | undefined, u: Partial<Card> | ((c: Card) => Partial<Card>)) {
    if (!name) return;
    setCards((all) => ({ ...all, [name]: { ...all[name], ...(typeof u === "function" ? u(all[name]) : u) } }));
  }
  function highlight(h: Partial<LiveHighlights>) { hl.current = { ...hl.current, ...h }; onHighlight(hl.current); }

  function apply(e: LiveEvent) {
    if (e.type === "node") {
      const card = NODE_CARD[e.node];
      if (e.phase === "start") setCard(card, { status: "working" });
      if (e.phase === "paused") setCard(card, { status: "paused", last: "Paused for a person's decision" });
      if (e.phase === "error") setCard(card, { status: "error" });
      if (e.phase === "end") {
        setDone((d) => new Set(d).add(e.node));
        setCard(card, (c) => ({ status: c.status === "error" ? "error" : "done", ms: c.ms + (e.ms ?? 0) }));
        const d = e.data ?? {};
        if (d.plan) setPlan(d.plan);
        if (d.affected_farm_ids) highlight({ affected: d.affected_farm_ids });
        if (d.proposals) highlight({ proposed: d.proposals.filter((p) => p.amount > 0).map((p) => p.farm_id) });
        if (d.compliance) highlight({ checked: Object.entries(d.compliance.farms).filter(([, s]) => s === "ready_for_approval" || s === "needs_investigation").map(([f]) => f) });
      }
    } else if (e.type === "step") {
      const s = e.step;
      setLog((l) => [...l.slice(-7), s]);
      setCard(s.agent, (c) => ({ steps: c.steps + 1, last: `${s.name}: ${s.detail}`,
        status: s.kind === "retry" || s.kind === "reroute" ? "retrying" : s.kind === "error" ? "error" : c.status === "idle" ? "working" : c.status === "retrying" && s.kind === "tool" ? "working" : c.status }));
    } else if (e.type === "result") {
      setRun(e.run);
      setRunning(false);
      if (e.run.status === "awaiting_human") setCard("Human gate", { status: "paused", last: "Paused for a person's decision" });
      const go = (e.run.actions ?? []).find((a) => a.kind === "read" && a.auto && a.path);
      if (go?.path) navigate(go.path);
    } else if (e.type === "error") {
      setError(e.detail); setRunning(false);
    }
  }

  function startPacer() {
    if (timer.current) return;
    timer.current = window.setInterval(() => {
      const e = queue.current.shift();
      if (e) apply(e);
    }, PACE_MS);
  }

  async function ask(q: string) {
    const t = q.trim();
    if (!t || running) return;
    const follow = pendingRequest(run);   // answering the agent's question: merge into the pending request
    abort.current?.abort();
    abort.current = new AbortController();
    queue.current = [];
    setAsked(t); setText(""); setRunning(true); setCards(fresh()); setLog([]); setPlan([]); setDone(new Set());
    setRun(null); setError(null); setGate("open"); setGateMsg(null);
    highlight({ affected: [], proposed: [], checked: [] });
    startPacer();
    try {
      await streamRequest(t, (e) => queue.current.push(e), abort.current.signal, follow);
    } catch (err) {
      if ((err as Error).name !== "AbortError") queue.current.push({ type: "error", detail: err instanceof Error ? err.message : "The live run failed" });
    }
  }

  async function confirm(a: SiteAction) {
    setGate("running");
    try {
      const r = await executeAction(a);
      setGate("done"); setGateMsg(r.message);
      setCard("Human gate", { status: "done", last: "A person sent the proposals to the claims queue" });
    } catch (e) {
      setGate("open"); setGateMsg(e instanceof Error ? e.message : "That didn't work. Nothing changed.");
    }
  }

  const write = run?.actions?.find((a) => a.kind === "write");
  const total = run?.compliance?.total_amount ?? 0;
  const ans = run?.answer;
  const message = run?.refusal ?? run?.clarification ?? [ans?.summary, ans?.unanswerable ? "The indexed documents don't cover this question." : ans?.text].filter(Boolean).join("\n\n");

  return (
    <div className="absolute top-3 left-3 bottom-9 z-20 w-[420px] max-w-[calc(100%-1.5rem)] rounded-2xl border border-line bg-surface/95 backdrop-blur-md shadow-2xl flex flex-col overflow-hidden" data-tour="live-agents">
      <div className="flex items-center justify-between px-4 py-2.5 bg-ink text-white">
        <div>
          <p className="font-semibold text-sm">Ask the agents · live</p>
          <p className="text-[11px] opacity-70">Every step streams from the LangGraph run as it happens</p>
        </div>
        <button onClick={onClose} aria-label="Close live agents" className="text-xl leading-none px-1 hover:opacity-80">×</button>
      </div>

      <div className="flex-1 overflow-y-auto p-3 space-y-3 text-xs">
        {!asked && (
          <div className="space-y-2">
            <p className="text-ink-muted">Ask a business question. The map lights up as the agents find affected farms.</p>
            {SAMPLES.map((s) => (
              <button key={s} onClick={() => ask(s)} className="block w-full text-left px-3 py-2 rounded-xl border border-line bg-sunken/60 text-ink-soft hover:border-accent">{s}</button>
            ))}
          </div>
        )}
        {asked && <div className="flex justify-end"><div className="max-w-[90%] rounded-2xl rounded-br-sm bg-accent text-white px-3 py-2 text-sm">{asked}</div></div>}

        {asked && plan.length > 0 && (
          <div className="flex flex-wrap gap-1 items-center">
            <span className="text-[10px] uppercase tracking-wider text-ink-muted mr-1">Plan</span>
            {plan.map((p, i) => (
              <span key={p + i} className={`px-2 py-0.5 rounded-full border font-mono text-[10px] ${done.has(p) ? "border-green-300 text-green-700 bg-green-50" : "border-line text-ink-muted"}`}>{p}</span>
            ))}
          </div>
        )}

        {asked && (
          <div className="grid grid-cols-2 gap-1.5">
            {CARDS.map((c) => {
              const s = cards[c.name];
              return (
                <div key={c.name} className={`rounded-xl border p-2 transition-all duration-300 ${STATUS_STYLE[s.status]}`}>
                  <div className="flex items-center justify-between gap-1">
                    <span className="font-semibold text-ink truncate">{c.icon} {c.name}</span>
                    <span className={`text-[10px] whitespace-nowrap ${s.status === "working" ? "text-accent animate-pulse" : s.status === "retrying" || s.status === "paused" ? "text-amber-700" : s.status === "error" ? "text-red-700" : "text-ink-muted"}`}>{STATUS_TEXT[s.status]}</span>
                  </div>
                  <p className="text-[10px] text-ink-muted truncate" title={s.last || c.what}>{s.last || c.what}</p>
                  {s.steps > 0 && <p className="text-[10px] text-ink-faint">{s.steps} step(s){s.ms ? ` · ${s.ms} ms` : ""}</p>}
                </div>
              );
            })}
          </div>
        )}

        {log.length > 0 && (
          <div className="rounded-xl bg-[#0b1220] text-[#d6e2f0] font-mono text-[10.5px] leading-relaxed p-2.5 space-y-0.5">
            {log.map((s) => (
              <div key={s.n} className="truncate" title={s.detail}>
                <span className={s.kind === "retry" || s.kind === "reroute" ? "text-amber-300" : s.kind === "error" ? "text-red-400" : s.kind === "handoff" ? "text-sky-300" : "text-teal-300"}>
                  {s.kind === "retry" ? "⟳" : s.kind === "reroute" ? "↻" : s.kind === "error" ? "✕" : s.kind === "handoff" ? "➜" : "→"}
                </span>{" "}
                <span className="text-white/60">{s.agent}</span> {s.name} <span className="text-white/50">{s.detail}</span>
              </div>
            ))}
          </div>
        )}

        {error && <div className="rounded-xl bg-red-50 border border-red-200 text-red-700 px-3 py-2">{error}</div>}

        {run && message && (
          <div className="rounded-2xl rounded-bl-sm bg-sunken text-ink px-3 py-2 text-sm whitespace-pre-wrap">
            {message}
            {run.citations?.length > 0 && (
              <ol className="mt-2 space-y-1 text-[11px] text-ink-muted list-decimal pl-4">
                {run.citations.map((c) => <li key={c.chunk_id} title={c.text}>{c.title}{c.section ? `, ${c.section}` : ""}{c.page ? `, page ${c.page}` : ""}</li>)}
              </ol>
            )}
            {run.grounding && run.status !== "out_of_scope" && (
              <p className="mt-2 text-[11px] text-green-700">✓ Grounding {Math.round((run.grounding.score ?? 1) * 100)}% · every number checked against its source</p>
            )}
          </div>
        )}

        {run && write && (
          <div className="rounded-xl border border-amber-300 bg-amber-50 p-3 space-y-2 text-ink">
            <p className="font-semibold text-amber-800">Needs your decision · {run.compliance.needs_human} claim(s), {inr(total)}</p>
            <p>{write.confirm}</p>
            {gate === "open" && (
              <div className="flex gap-2">
                <button onClick={() => confirm(write)} className="px-3 py-1 rounded-full bg-accent text-white font-semibold">Confirm</button>
                <button onClick={() => { setGate("cancelled"); setGateMsg("Cancelled. Nothing changed."); }} className="px-3 py-1 rounded-full border border-line-strong text-ink-soft">Cancel</button>
              </div>
            )}
            {gate === "running" && <p className="text-ink-muted">Working…</p>}
            {gateMsg && <p className={gate === "done" ? "text-green-700" : "text-ink-muted"}>{gate === "done" ? "✓ " : ""}{gateMsg}</p>}
            {gate === "done" && <button onClick={() => navigate("/insurer/claims?status=AWAITING_APPROVAL")} className="text-accent underline">Open the claims queue</button>}
          </div>
        )}
        {running && <p className="text-ink-muted animate-pulse">Agents are working…</p>}
        <div ref={end} />
      </div>

      <form onSubmit={(e) => { e.preventDefault(); ask(text); }} className="border-t border-line p-2 flex gap-2">
        <input value={text} onChange={(e) => setText(e.target.value)} maxLength={2000} placeholder="Ask the agents…" aria-label="Your request"
          className="flex-1 bg-paper border border-line rounded-full px-3 py-2 text-sm text-ink placeholder-gray-500" />
        <button type="submit" disabled={running || !text.trim()} className="px-4 py-2 rounded-full bg-accent text-white text-sm font-semibold disabled:opacity-40">Ask</button>
      </form>
    </div>
  );
}
