/**
 * Animated map of the real LangGraph workflow (backend/app/services/agents/graph.py): the orchestrator
 * (planner + router) sits in the middle and invokes each agent node in turn, following the
 * investigate_event plan, including the weather retry/reroute and the sensor evidence-expansion loop.
 * The sequence is the route of a real offline run. Respects prefers-reduced-motion (static, no pulses).
 */
import { useEffect, useMemo, useState } from "react";

type Tone = "ok" | "warn" | "pause";
const NODES = [
  { id: "intake", label: "Intake", icon: "📝" },
  { id: "weather", label: "Weather", icon: "☁️" },
  { id: "storm", label: "Storm", icon: "⛈️" },
  { id: "sensor", label: "Sensors", icon: "📡" },
  { id: "evidence_expansion", label: "Evidence+", icon: "🛰️" },
  { id: "claims", label: "Claims", icon: "₹" },
  { id: "grounding", label: "Grounding", icon: "🔎" },
  { id: "compliance", label: "Compliance", icon: "⚖️" },
  { id: "knowledge", label: "Knowledge", icon: "📚" },
  { id: "human_gate", label: "Human gate", icon: "✋" },
] as const;

const SEQ: { node: string; text: string; tone: Tone }[] = [
  { node: "intake", text: "parse_request → investigate_event · Nagpur · today", tone: "ok" },
  { node: "weather", text: "open_meteo failed twice · retrying with backoff", tone: "warn" },
  { node: "weather", text: "↻ reroute → imd_district_rainfall · peak 45 mm/hr", tone: "warn" },
  { node: "storm", text: "evaluate_scenario · 8 of 8 farms above trigger", tone: "ok" },
  { node: "sensor", text: "get_sensor_findings · 3 faulty gauges excluded", tone: "ok" },
  { node: "evidence_expansion", text: "↻ evidence too weak · widen the network to 30 sensors", tone: "warn" },
  { node: "sensor", text: "re-estimate rain per farm with 30 sensors", tone: "ok" },
  { node: "claims", text: "calculate_claim ×8 · ₹3,40,274 from the claim engine", tone: "ok" },
  { node: "grounding", text: "check_grounding · 8 of 8 proposals match their sources", tone: "ok" },
  { node: "compliance", text: "budget, duplicates, limits, evidence · all checked", tone: "ok" },
  { node: "knowledge", text: "search_knowledge · 6 passages → cited answer", tone: "ok" },
  { node: "human_gate", text: "interrupt() · paused until a person decides", tone: "pause" },
];
const STEP_MS = 1700;
const W = 720, H = 460, CX = W / 2, CY = H / 2, RX = 285, RY = 175;

function usePrefersReducedMotion() {
  const [r, setR] = useState(() => typeof window !== "undefined" && window.matchMedia?.("(prefers-reduced-motion: reduce)").matches);
  useEffect(() => {
    const m = window.matchMedia?.("(prefers-reduced-motion: reduce)");
    if (!m) return;
    const on = () => setR(m.matches);
    m.addEventListener("change", on);
    return () => m.removeEventListener("change", on);
  }, []);
  return r;
}

export default function AgentGraph() {
  const reduced = usePrefersReducedMotion();
  const [t, setT] = useState(0);              // ms since start
  useEffect(() => {
    if (reduced) return;
    let raf = 0; const t0 = performance.now();
    const tick = (now: number) => { setT(Math.max(0, now - t0)); raf = requestAnimationFrame(tick); };
    raf = requestAnimationFrame(tick);
    return () => cancelAnimationFrame(raf);
  }, [reduced]);

  const pos = useMemo(() => Object.fromEntries(NODES.map((n, i) => {
    const a = -Math.PI / 2 + (i / NODES.length) * Math.PI * 2;
    return [n.id, { x: CX + RX * Math.cos(a), y: CY + RY * Math.sin(a) }];
  })), []);

  const cycle = SEQ.length * STEP_MS + 1600;     // hold on the human gate before looping
  const tc = t % cycle;
  const idx = reduced ? SEQ.length - 1 : Math.max(0, Math.min(SEQ.length - 1, Math.floor(tc / STEP_MS)));
  const phase = reduced ? 1 : Math.min(1, (tc - idx * STEP_MS) / STEP_MS);
  const cur = SEQ[idx];
  const visited = new Set(SEQ.slice(0, idx).map((s) => s.node));
  const p = pos[cur.node];
  // pulse goes out (orchestrator → agent) then returns with the result
  const k = phase < 0.5 ? phase * 2 : 2 - phase * 2;
  const px = CX + (p.x - CX) * k, py = CY + (p.y - CY) * k;
  const toneCol = cur.tone === "warn" ? "#E0A43A" : cur.tone === "pause" ? "#E0A43A" : "#5A8A72";

  return (
    <div className="bg-ink rounded-[2.5rem] p-5 sm:p-8 text-white overflow-hidden">
      <div className="flex flex-wrap items-end justify-between gap-3 mb-2">
        <div>
          <p className="text-[11px] font-semibold uppercase tracking-[0.3em] text-white/50">The orchestrator</p>
          <h2 className="text-3xl sm:text-4xl font-extrabold tracking-tight">One planner, many agents</h2>
        </div>
        <p className="text-sm text-white/60 max-w-md">The LangGraph planner writes the route and the router invokes each agent in turn. Weak evidence or a failed tool sends it back round the loop.</p>
      </div>
      <svg viewBox={`0 0 ${W} ${H}`} className="w-full h-auto" role="img" aria-label="Animated graph: the orchestrator invokes each agent in turn">
        <defs>
          <radialGradient id="ag-core" cx="50%" cy="50%" r="50%"><stop offset="0%" stopColor="#8FBDA4" stopOpacity="0.55" /><stop offset="100%" stopColor="#8FBDA4" stopOpacity="0" /></radialGradient>
        </defs>
        {/* reroute loop: sensors ⇄ evidence expansion */}
        <path d={`M${pos.sensor.x},${pos.sensor.y} Q${(pos.sensor.x + pos.evidence_expansion.x) / 2 + 40},${(pos.sensor.y + pos.evidence_expansion.y) / 2 + 30} ${pos.evidence_expansion.x},${pos.evidence_expansion.y}`}
          fill="none" stroke="#E0A43A" strokeOpacity={cur.node === "evidence_expansion" ? 0.9 : 0.3} strokeWidth="2" strokeDasharray="5 5" />
        {NODES.map((n) => {
          const q = pos[n.id]; const active = n.id === cur.node;
          return <line key={n.id} x1={CX} y1={CY} x2={q.x} y2={q.y} stroke={active ? toneCol : "#ffffff"} strokeOpacity={active ? 0.9 : visited.has(n.id) ? 0.35 : 0.12} strokeWidth={active ? 3 : 1.5} />;
        })}
        <circle cx={CX} cy={CY} r={95} fill="url(#ag-core)" opacity={reduced ? 0.6 : 0.55 + 0.25 * Math.sin(t / 400)} />
        <circle cx={CX} cy={CY} r={58} fill="#1c2030" stroke="#8FBDA4" strokeWidth="2" />
        <text x={CX} y={CY - 6} textAnchor="middle" fontSize="15" fontWeight="800" fill="#fff">Orchestrator</text>
        <text x={CX} y={CY + 14} textAnchor="middle" fontSize="11" fill="#ffffff" fillOpacity="0.6">planner + router</text>
        {!reduced && <>
          <circle cx={px} cy={py} r={9} fill={toneCol} opacity={0.35} />
          <circle cx={px} cy={py} r={5} fill={toneCol} />
        </>}
        {NODES.map((n) => {
          const q = pos[n.id]; const active = n.id === cur.node; const done = visited.has(n.id);
          const stroke = active ? toneCol : done ? "#8FBDA4" : "#ffffff";
          return (
            <g key={n.id} transform={`translate(${q.x},${q.y})`}>
              {active && <circle r={44} fill={toneCol} opacity={0.18} />}
              <circle r={34} fill="#262A3B" stroke={stroke} strokeOpacity={active || done ? 1 : 0.25} strokeWidth={active ? 3 : 1.5} />
              <text y={-2} textAnchor="middle" fontSize="20">{n.icon}</text>
              <text y={20} textAnchor="middle" fontSize="10.5" fontWeight="700" fill="#fff" fillOpacity={active || done ? 1 : 0.6}>{n.label}</text>
            </g>
          );
        })}
      </svg>
      <div className="mt-2 rounded-2xl bg-white/5 border border-white/10 px-4 py-3 font-mono text-xs sm:text-sm flex items-center gap-3" aria-live="off">
        <span className="shrink-0 px-2 py-0.5 rounded-full text-[10px] font-bold uppercase tracking-wider" style={{ background: toneCol, color: "#1c2030" }}>
          {reduced ? "route" : `step ${idx + 1}/${SEQ.length}`}
        </span>
        <span className="truncate">{reduced ? "intake → weather ↻ → storm → sensors ⇄ evidence+ → claims → grounding → compliance → knowledge → human gate" : <><b className="text-white">{NODES.find((n) => n.id === cur.node)?.label}</b> <span className="text-white/70">{cur.text}</span></>}</span>
      </div>
    </div>
  );
}
