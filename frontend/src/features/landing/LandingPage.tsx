/**
 * Landing page, organised around the project brief: an agentic AI workflow that interprets a business
 * request, reasons across steps, retrieves enterprise knowledge, calls tools, answers in a structured,
 * cited form, and keeps a person in charge, with hallucination checks, evals, failure handling and deployment.
 * Eval scores come from evalSnapshot.json (backend/scripts/export_eval_snapshot.py).
 */
import { useState } from "react";
import { Link } from "react-router-dom";
import { useAuth } from "../../hooks/useAuth";
import Logo from "../shared/Logo";
import { homeFor } from "../shared/nav";
import { INTRO_SRC } from "../tour/IntroVideo";
import evals from "./evalSnapshot.json";
import AgentGraph from "./AgentGraph";

const FLOW = [
  { icon: "📝", name: "Intake", what: "Reads the request" },
  { icon: "🧭", name: "Planner", what: "Writes the plan" },
  { icon: "⛈️", name: "Storm", what: "Weather APIs" },
  { icon: "📡", name: "Sensors", what: "Gauge trust" },
  { icon: "₹", name: "Claims", what: "Claim engine" },
  { icon: "🔎", name: "Grounding", what: "Hallucination check" },
  { icon: "📚", name: "Knowledge", what: "Cited rules" },
  { icon: "✋", name: "You", what: "Approve or not" },
];

const BRIEF = [
  { icon: "💬", title: "Interprets a business request", body: "Plain English in, structured intent out: district, dates, rainfall, claim or policy. Rules first, the model only fills gaps, and requests to approve or pay are refused.", where: "Chat bubble · Ask ClaimPilot" },
  { icon: "🧭", title: "Reasons across multiple steps", body: "A LangGraph planner writes the route for each intent. A router follows it and re-plans when evidence is weak or a check fails.", where: "Command Centre · live agents" },
  { icon: "📚", title: "Retrieves enterprise knowledge", body: "542 passages from the PMFBY, RWBCIS and WINDS guidelines plus each farmer's policy term sheet. Every sentence of an answer cites its passage.", where: "Ask ClaimPilot · citations" },
  { icon: "🔧", title: "Invokes external tools and APIs", body: "Open-Meteo and IMD rainfall, a sensor network with ML fault detection, a Gaussian-process rain estimate and the deterministic claim engine.", where: "Command Centre · tool log" },
  { icon: "🧾", title: "Generates a structured response", body: "Each run returns one typed record: status, plan, route, per-farm proposals, citations, grounding score and a timed trace of every step.", where: "Ask ClaimPilot · run record" },
  { icon: "✋", title: "Human-in-the-loop approval", body: "The run pauses at a real interrupt. A person confirms, then a different reviewer approves each claim. Large claims need two reviewers.", where: "Claims queue · four-eyes rule" },
  { icon: "🔎", title: "Hallucination checks", body: "Every amount is re-derived by the engine, every number in an explanation must appear in its source, and a failed check re-routes the run.", where: "Grounding panel" },
  { icon: "📊", title: "Evaluation metrics", body: "30 business requests scored on intent, tools, retrieval, faithfulness, safety and latency. CI fails the build when a gate is missed.", where: "backend/evals · CI" },
  { icon: "🛟", title: "Failure handling", body: "Timeouts, retries with backoff, fallback weather sources, circuit breakers on the model, run budgets, and checkpoints that resume after a crash.", where: "Trace · retry and reroute steps" },
  { icon: "🚀", title: "Production-ready service", body: "FastAPI and React in Docker, deployed on Render with health checks, role-based access from Firebase custom claims and a full audit log.", where: "render.yaml · /health/ready" },
];

const pct = (v: number | null | undefined) => (v == null ? "–" : `${Math.round(v * 100)}%`);
const SCORES = [
  { label: "Cases passed", value: pct(evals.pass_rate), sub: `${evals.cases} business requests` },
  { label: "Answer faithfulness", value: evals.faithfulness.toFixed(2), sub: "statements supported by sources" },
  { label: "Hallucinations caught", value: pct(evals.hallucination_catch_rate), sub: "injected errors flagged" },
  { label: "False approvals", value: String(evals.false_approvals), sub: "the agent never approves" },
  { label: "Right tools and route", value: pct(Math.min(evals.tool_correct, evals.route_correct)), sub: "for every intent" },
  { label: "p95 latency", value: `${Math.round(evals.latency_p95_ms)} ms`, sub: "offline run" },
];

export default function LandingPage() {
  const { user } = useAuth();
  const [videoReady, setVideoReady] = useState(false);
  const cta = user
    ? <Link to={homeFor(user.role)} className="px-8 py-3.5 bg-accent text-white font-semibold rounded-full hover:bg-accent-dark transition shadow-lift">Go to your dashboard →</Link>
    : <>
        <Link to="/login" className="px-8 py-3.5 bg-accent text-white font-semibold rounded-full hover:bg-accent-dark transition shadow-lift">Try a demo login →</Link>
        <a href="#film" className="px-8 py-3.5 bg-surface/70 backdrop-blur-md text-ink font-semibold rounded-full hover:bg-surface border border-line-strong transition">Watch the 90-second film</a>
      </>;

  return (
    <div>
      {/* Hero */}
      <section className="relative -mt-[80px] min-h-[88vh] flex items-center justify-center overflow-hidden">
        <video src="/gemini_generated_video_64395702.mp4" autoPlay muted loop playsInline preload="auto" onCanPlay={() => setVideoReady(true)} aria-hidden="true"
          className={`pointer-events-none absolute inset-0 h-full w-full object-cover transition-opacity duration-[2000ms] ease-out ${videoReady ? "opacity-[0.6]" : "opacity-0"}`} />
        <div className="absolute inset-0 pointer-events-none bg-gradient-to-b from-paper/70 via-paper/30 to-paper" />
        <div className="relative max-w-4xl mx-auto px-6 pt-32 pb-24 text-center space-y-7">
          <Logo size={84} className="mx-auto drop-shadow-xl" />
          <span className="inline-block px-5 py-2 rounded-full bg-surface/60 backdrop-blur-md border border-line text-ink-soft text-sm font-medium">
            An agentic AI workflow for crop-insurance claims
          </span>
          <h1 className="text-5xl sm:text-7xl font-extrabold leading-[1.02] tracking-tighter text-ink">
            One business request.<br /><span className="text-accent">Agents do the work. People decide.</span>
          </h1>
          <p className="text-lg sm:text-xl text-ink-soft max-w-2xl mx-auto leading-relaxed">
            Ask about a storm in plain English. ClaimPilot plans the steps, calls weather and sensor tools, reads the
            scheme rules, checks every number, and hands you a cited answer to approve.
          </p>
          <div className="flex flex-wrap justify-center gap-4 pt-2">{cta}</div>
        </div>
      </section>

      <div className="max-w-6xl mx-auto px-6 pb-20 space-y-24">
        {/* How a request flows */}
        <section className="space-y-8">
          <div className="text-center space-y-2">
            <p className="text-[11px] font-semibold uppercase tracking-[0.3em] text-ink-faint">How a request flows</p>
            <h2 className="text-4xl sm:text-5xl font-extrabold tracking-tighter text-ink">Eight steps, every one recorded</h2>
          </div>
          <div className="bg-surface border border-line rounded-[2rem] shadow-card p-5 sm:p-6">
            <div className="rounded-2xl bg-sunken border border-line px-4 py-3 text-ink-soft text-sm sm:text-base">
              <span className="text-ink-faint mr-2">Request</span>“Heavy rain hit Nagpur today. Which insured farms qualify for a payout?”
            </div>
            <ol className="mt-5 grid grid-cols-2 sm:grid-cols-4 lg:grid-cols-8 gap-2">
              {FLOW.map((s, i) => (
                <li key={s.name} className={`rounded-2xl border p-3 text-center ${i === FLOW.length - 1 ? "border-amber-300 bg-amber-50" : "border-line bg-paper"}`}>
                  <div className="text-2xl">{s.icon}</div>
                  <div className="mt-1 font-bold text-ink text-sm">{i + 1}. {s.name}</div>
                  <div className="text-[11px] text-ink-muted">{s.what}</div>
                </li>
              ))}
            </ol>
            <p className="mt-4 text-sm text-ink-muted text-center">Every amount comes from the deterministic claim engine, never from the model. Watch it happen live in the Command Centre.</p>
          </div>
        </section>

        {/* The orchestrator and its agents, animated */}
        <section><AgentGraph /></section>

        {/* The brief, line by line */}
        <section className="space-y-8">
          <div className="text-center space-y-2">
            <p className="text-[11px] font-semibold uppercase tracking-[0.3em] text-ink-faint">The brief, line by line</p>
            <h2 className="text-4xl sm:text-5xl font-extrabold tracking-tighter text-ink">Everything an agentic workflow needs</h2>
          </div>
          <div className="grid sm:grid-cols-2 lg:grid-cols-3 gap-4">
            {BRIEF.map((b) => (
              <div key={b.title} className="bg-surface shadow-card border border-line rounded-[1.75rem] p-6 flex flex-col gap-3 hover:-translate-y-0.5 hover:shadow-lift transition">
                <div className="w-12 h-12 rounded-2xl bg-accent-soft grid place-items-center text-2xl">{b.icon}</div>
                <h3 className="font-bold text-ink text-lg leading-snug">{b.title}</h3>
                <p className="text-sm text-ink-soft leading-relaxed flex-1">{b.body}</p>
                <p className="text-[11px] font-semibold uppercase tracking-wider text-accent">Where: {b.where}</p>
              </div>
            ))}
          </div>
        </section>

        {/* Eval scores */}
        <section className="bg-ink text-white rounded-[2.5rem] p-8 sm:p-10 space-y-6">
          <div className="flex flex-wrap items-end justify-between gap-3">
            <div>
              <p className="text-[11px] font-semibold uppercase tracking-[0.3em] text-white/50">Evaluation metrics</p>
              <h2 className="text-3xl sm:text-4xl font-extrabold tracking-tight">Measured on every build</h2>
            </div>
            <span className={`text-xs px-3 py-1 rounded-full border ${evals.gates_passed ? "border-green-400/50 text-green-300" : "border-red-400/50 text-red-300"}`}>
              {evals.gates_passed ? "✓ All gates passed" : "Some gates missed"} · run {new Date(evals.run_at).toLocaleDateString()}
            </span>
          </div>
          <div className="grid grid-cols-2 md:grid-cols-3 gap-3">
            {SCORES.map((s) => (
              <div key={s.label} className="rounded-2xl bg-white/5 border border-white/10 p-5">
                <div className="text-3xl sm:text-4xl font-extrabold tracking-tight">{s.value}</div>
                <div className="text-sm font-semibold mt-1">{s.label}</div>
                <div className="text-xs text-white/50">{s.sub}</div>
              </div>
            ))}
          </div>
        </section>

        {/* Film */}
        <section id="film" className="space-y-6 scroll-mt-28">
          <div className="text-center space-y-2">
            <p className="text-[11px] font-semibold uppercase tracking-[0.3em] text-ink-faint">90 seconds, no sound</p>
            <h2 className="text-4xl sm:text-5xl font-extrabold tracking-tighter text-ink">Follow one request end to end</h2>
          </div>
          <video src={INTRO_SRC} poster="/intro/claimpilot-intro.jpg" controls muted playsInline preload="none"
            className="w-full aspect-video rounded-[2rem] shadow-lift border border-line bg-black" />
        </section>

        {/* Logins */}
        <section className="bg-surface rounded-[2.5rem] border border-line shadow-card p-8 sm:p-10 grid md:grid-cols-[1.2fr_1fr] gap-8 items-center">
          <div className="space-y-3">
            <h2 className="text-3xl sm:text-4xl font-extrabold tracking-tight text-ink">Four logins, four jobs</h2>
            <p className="text-ink-soft">The <b>Insurer</b> runs the agents and recommends. The <b>Admin</b> is the second reviewer and releases payments.
              The <b>Auditor</b> checks everything and changes nothing. The <b>Farmer</b> registers farms and follows claims.
              Each login opens with its own short tutorial.</p>
            <div className="flex flex-wrap gap-3 pt-2">{cta}</div>
          </div>
          <div className="grid grid-cols-2 gap-3 text-sm">
            {[["🛰️", "Insurer", "Investigate and recommend"], ["🛡️", "Admin", "Second approval, payments"], ["📋", "Auditor", "Read-only audit"], ["🌾", "Farmer", "Farms and claims"]].map(([i, t, d]) => (
              <div key={t} className="rounded-2xl border border-line bg-paper p-4">
                <div className="text-2xl">{i}</div><div className="font-bold text-ink mt-1">{t}</div><div className="text-xs text-ink-muted">{d}</div>
              </div>
            ))}
          </div>
        </section>
      </div>
    </div>
  );
}
