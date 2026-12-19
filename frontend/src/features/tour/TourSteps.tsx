/**
 * The practice screens shown inside the tour. They are small, self-contained copies of the real
 * screens filled with fixed demo data: nothing here calls the API, so the tour never touches a
 * real request, run or claim.
 */
import { useEffect, useRef, useState } from "react";
import type { TourKey } from "./strings";

export type T = (key: TourKey, vars?: Record<string, string | number>) => string;

const reducedMotion = () =>
  typeof window !== "undefined" && window.matchMedia?.("(prefers-reduced-motion: reduce)").matches;

/* ── Welcome ─────────────────────────────────────────────────────────── */

export function WelcomeStep({ t }: { t: T }) {
  const parts: TourKey[] = ["welcome.p1", "welcome.p2", "welcome.p3", "welcome.p4"];
  return (
    <div className="space-y-4">
      <p className="text-ink-soft text-sm leading-relaxed">{t("welcome.body")}</p>
      <ol className="grid grid-cols-1 sm:grid-cols-2 gap-2">
        {parts.map((k, i) => (
          <li key={k} className="flex items-center gap-2.5 rounded-xl border border-line bg-sunken/60 px-3 py-2.5">
            <span className="grid place-items-center h-6 w-6 shrink-0 rounded-full bg-accent text-white text-xs font-bold">{i + 1}</span>
            <span className="text-ink text-sm font-semibold">{t(k)}</span>
          </li>
        ))}
      </ol>
      <p className="text-ink-muted text-xs">{t("welcome.time")}</p>
    </div>
  );
}

/* ── 1. Ask in plain words ───────────────────────────────────────────── */

export const SAMPLES: TourKey[] = ["ask.s1", "ask.s2", "ask.s3"];

export function AskStep({ t, sample, setSample, sent, onSend }: {
  t: T; sample: number; setSample: (i: number) => void; sent: boolean; onSend: () => void;
}) {
  const full = t(SAMPLES[sample]);
  const [typed, setTyped] = useState(reducedMotion() ? full : "");

  // Type the chosen sample out, so it reads as a request being written.
  useEffect(() => {
    if (reducedMotion()) { setTyped(full); return; }
    setTyped("");
    let i = 0;
    const id = window.setInterval(() => {
      i += 2;
      setTyped(full.slice(0, i));
      if (i >= full.length) window.clearInterval(id);
    }, 18);
    return () => window.clearInterval(id);
  }, [full]);

  return (
    <div className="space-y-3">
      <p className="text-ink-soft text-sm leading-relaxed">{t("ask.body")}</p>
      <div className="rounded-2xl border border-line-strong bg-surface p-3 shadow-sm">
        <label htmlFor="tour-request" className="text-[11px] font-bold uppercase tracking-widest text-ink-muted">{t("ask.label")}</label>
        <textarea id="tour-request" readOnly value={typed} rows={3}
          className="mt-1 w-full resize-none border-0 bg-transparent p-0 text-sm text-ink focus:outline-none focus:ring-0" />
        <div className="flex items-center justify-end">
          <button type="button" onClick={onSend} disabled={sent}
            className="px-4 py-1.5 rounded-full bg-accent text-white text-sm font-semibold hover:bg-accent-dark disabled:opacity-50 transition">
            {sent ? "✓" : t("ask.send")}
          </button>
        </div>
      </div>
      <div>
        <p className="text-[11px] font-bold uppercase tracking-widest text-ink-muted mb-1.5">{t("ask.samples")}</p>
        <div className="flex flex-col gap-1.5">
          {SAMPLES.map((k, i) => (
            <button key={k} type="button" onClick={() => setSample(i)} aria-pressed={i === sample}
              className={`text-left text-xs rounded-xl border px-3 py-2 transition ${i === sample ? "border-accent bg-accent-soft text-ink" : "border-line bg-sunken/60 text-ink-soft hover:border-line-strong"}`}>
              {t(k)}
            </button>
          ))}
        </div>
      </div>
      {sent && <p role="status" className="text-accent-dark text-xs font-semibold">{t("ask.sent")}</p>}
    </div>
  );
}

/* ── 2. Watch the agents work ────────────────────────────────────────── */

const AGENTS: { name: TourKey; detail: TourKey; icon: string }[] = [
  { name: "agents.a1", detail: "agents.d1", icon: "📥" },
  { name: "agents.a2", detail: "agents.d2", icon: "🧭" },
  { name: "agents.a3", detail: "agents.d3", icon: "🌧️" },
  { name: "agents.a4", detail: "agents.d4", icon: "📡" },
  { name: "agents.a5", detail: "agents.d5", icon: "🧮" },
  { name: "agents.a6", detail: "agents.d6", icon: "🔎" },
  { name: "agents.a7", detail: "agents.d7", icon: "🛡️" },
];

export function AgentsStep({ t }: { t: T }) {
  // `active` is the agent now working; everything before it is done. AGENTS.length means all done.
  const [active, setActive] = useState(reducedMotion() ? AGENTS.length : 0);
  const [runId, setRunId] = useState(0);
  const listRef = useRef<HTMLOListElement>(null);

  useEffect(() => {
    if (reducedMotion()) { setActive(AGENTS.length); return; }
    setActive(0);
    let n = 0;
    const id = window.setInterval(() => {
      n += 1;
      setActive(n);
      if (n >= AGENTS.length) window.clearInterval(id);
    }, 650);
    return () => window.clearInterval(id);
  }, [runId]);

  // Keep the working agent in view on short screens.
  useEffect(() => {
    listRef.current?.querySelector<HTMLElement>(`[data-i="${Math.min(active, AGENTS.length - 1)}"]`)
      ?.scrollIntoView({ block: "nearest", behavior: reducedMotion() ? "auto" : "smooth" });
  }, [active]);

  const finished = active >= AGENTS.length;
  return (
    <div className="space-y-3">
      <p className="text-ink-soft text-sm leading-relaxed">{t("agents.body")}</p>
      <ol ref={listRef} className="relative space-y-1.5 max-h-[300px] sm:max-h-[440px] overflow-y-auto pr-1" aria-live="polite">
        {AGENTS.map((a, i) => {
          const state = i < active ? "done" : i === active ? "working" : "waiting";
          return (
            <li key={a.name} data-i={i}
              className={`flex gap-2.5 rounded-xl border px-3 py-2 transition-all duration-300 ${
                state === "working" ? "border-accent bg-accent-soft shadow-sm" :
                state === "done" ? "border-line bg-surface" : "border-line/60 bg-sunken/40 opacity-50"}`}>
              <span className={`grid place-items-center h-7 w-7 shrink-0 rounded-lg text-sm ${state === "waiting" ? "bg-sunken" : "bg-surface border border-line"}`}>
                {state === "done" ? "✓" : a.icon}
              </span>
              <div className="min-w-0">
                <p className="text-ink text-[13px] font-semibold flex items-center gap-2">
                  {t(a.name)}
                  {state === "working" && <span className="text-[10px] font-bold text-accent animate-pulse">{t("agents.working")}</span>}
                </p>
                {state !== "waiting" && <p className="text-ink-muted text-xs leading-snug">{t(a.detail)}</p>}
              </div>
            </li>
          );
        })}
      </ol>
      <div className="flex items-center justify-between gap-3 min-h-[28px]">
        {finished
          ? <p role="status" className="text-accent-dark text-xs font-semibold">{t("agents.finished")}</p>
          : <span />}
        {finished && (
          <button type="button" onClick={() => setRunId((r) => r + 1)}
            className="shrink-0 text-xs font-semibold text-accent hover:underline">↻ {t("agents.replay")}</button>
        )}
      </div>
    </div>
  );
}

/* ── 3. Approve the claim ────────────────────────────────────────────── */

export type Decision = "none" | "approved" | "held";

export function ApproveStep({ t, decision, setDecision }: { t: T; decision: Decision; setDecision: (d: Decision) => void }) {
  const checks: TourKey[] = ["approve.c1", "approve.c2", "approve.c3"];
  return (
    <div className="space-y-3">
      <p className="text-ink-soft text-sm leading-relaxed">{t("approve.body")}</p>
      <div className="rounded-2xl border border-line-strong bg-surface p-4 shadow-sm space-y-3">
        <div className="flex items-start justify-between gap-3">
          <div>
            <p className="text-ink font-bold">{t("approve.farm")}</p>
            <p className="text-ink-muted text-xs">{t("approve.event")}</p>
          </div>
          <div className="text-right">
            <p className="text-[10px] font-bold uppercase tracking-widest text-ink-muted">{t("approve.amount")}</p>
            <p className="text-ink text-lg font-extrabold">₹18,400</p>
          </div>
        </div>
        <ul className="space-y-1">
          {checks.map((k) => (
            <li key={k} className="flex items-center gap-2 text-xs text-ink-soft">
              <span className="grid place-items-center h-4 w-4 rounded-full bg-accent-soft text-accent-dark text-[10px] font-bold">✓</span>{t(k)}
            </li>
          ))}
        </ul>
        {decision === "none" ? (
          <div className="flex gap-2">
            <button type="button" onClick={() => setDecision("approved")}
              className="flex-1 py-2 rounded-full bg-accent text-white text-sm font-semibold hover:bg-accent-dark transition">{t("approve.approve")}</button>
            <button type="button" onClick={() => setDecision("held")}
              className="flex-1 py-2 rounded-full border border-line-strong text-ink text-sm font-semibold hover:bg-sunken transition">{t("approve.hold")}</button>
          </div>
        ) : (
          <div role="status" className={`rounded-xl px-3 py-2 text-xs font-semibold flex items-center justify-between gap-3 ${decision === "approved" ? "bg-accent-soft text-accent-dark" : "bg-gold-soft text-gold"}`}>
            <span>{t(decision === "approved" ? "approve.approved" : "approve.held")}</span>
            <button type="button" onClick={() => setDecision("none")} className="shrink-0 underline">{t("approve.undo")}</button>
          </div>
        )}
      </div>
    </div>
  );
}

/* ── 4. Read the cited answer ────────────────────────────────────────── */

const CITES: { src: TourKey; sec: TourKey; txt: TourKey; page: number }[] = [
  { src: "cited.src1", sec: "cited.sec1", txt: "cited.txt1", page: 1 },
  { src: "cited.src2", sec: "cited.sec2", txt: "cited.txt2", page: 2 },
  { src: "cited.src3", sec: "cited.sec3", txt: "cited.txt3", page: 3 },
];

export function CitedStep({ t }: { t: T }) {
  const [open, setOpen] = useState<number | null>(null);
  const sentences: TourKey[] = ["cited.a1", "cited.a2", "cited.a3"];
  const c = open != null ? CITES[open] : null;
  return (
    <div className="space-y-3">
      <p className="text-ink-soft text-sm leading-relaxed">{t("cited.body")}</p>
      <div className="rounded-2xl border border-line-strong bg-surface p-4 shadow-sm space-y-2">
        <p className="text-ink text-sm font-bold">{t("cited.q")}</p>
        <p className="text-ink-soft text-sm leading-relaxed">
          {sentences.map((k, i) => (
            <span key={k}>
              {t(k)}
              <button type="button" onClick={() => setOpen(open === i ? null : i)} aria-expanded={open === i}
                aria-label={`${i + 1}: ${t(CITES[i].src)}`}
                className={`mx-1 inline-grid place-items-center h-5 min-w-[20px] px-1 rounded-md text-[11px] font-bold align-text-top transition ${open === i ? "bg-accent text-white" : "bg-accent-soft text-accent-dark hover:bg-accent hover:text-white"}`}>
                {i + 1}
              </button>{" "}
            </span>
          ))}
        </p>
        {c ? (
          <div className="rounded-xl border border-accent/40 bg-accent-soft/50 p-3 text-xs space-y-1">
            <div className="flex items-start justify-between gap-2">
              <p className="text-ink font-semibold">[{open! + 1}] {t(c.src)}</p>
              <button type="button" onClick={() => setOpen(null)} className="text-ink-muted hover:text-ink" aria-label={t("cited.close")}>✕</button>
            </div>
            <p className="text-ink-muted">{t("cited.section")}: {t(c.sec)} · {t("cited.page", { n: c.page })}</p>
            <blockquote className="border-l-2 border-accent pl-2 text-ink-soft italic">“{t(c.txt)}”</blockquote>
          </div>
        ) : (
          <p className="text-ink-faint text-xs">{t("cited.hint")}</p>
        )}
      </div>
    </div>
  );
}

/* ── Done ────────────────────────────────────────────────────────────── */

export function DoneStep({ t }: { t: T }) {
  return (
    <div className="space-y-3 text-center sm:text-left">
      <div className="text-4xl" aria-hidden>🎉</div>
      <p className="text-ink-soft text-sm leading-relaxed">{t("done.body")}</p>
    </div>
  );
}
