/**
 * First-visit guided tour.
 *
 * Opens by itself the first time someone visits the site (once per browser), can be skipped from
 * every step, and can be replayed from the Tour button in the Navbar. It walks through the whole
 * loop with practice data: ask in plain words, watch the agents work, approve a claim, read the
 * cited answer. Nothing in the tour calls the API.
 */
import { createContext, ReactNode, useCallback, useContext, useEffect, useMemo, useRef, useState } from "react";
import { useLocation, useNavigate } from "react-router-dom";
import { useAuth } from "../../hooks/useAuth";
import { useI18n } from "../../i18n";
import { tourText, TourKey } from "./strings";
import { Spotlight } from "./Spotlight";
import IntroVideo, { introSeen, markIntroSeen } from "./IntroVideo";
import RoleTour, { markRoleTourSeen, roleTourSeen } from "./RoleTour";
import { AgentsStep, ApproveStep, AskStep, CitedStep, Decision, DoneStep, T, WelcomeStep } from "./TourSteps";

/** Bump the version to show the tour again to everyone after it changes a lot. */
export const TOUR_DONE_KEY = "claimpilot.tour.v1.done";
/** Pages where the tour never opens by itself: people there are in the middle of signing in. */
const NO_AUTOSTART = ["/login", "/register"];

interface TourApi { start: () => void; startSpotlight: () => void; playIntro: () => void; startRoleTour: () => void; isOpen: boolean }
const TourCtx = createContext<TourApi>({ start: () => {}, startSpotlight: () => {}, playIntro: () => {}, startRoleTour: () => {}, isOpen: false });
/** The real page the spotlight walks through. */
export const ASSISTANT_PATH = "/insurer/assistant";
export const useTour = () => useContext(TourCtx);

function seen(): boolean {
  try { return localStorage.getItem(TOUR_DONE_KEY) != null; } catch { return true; /* storage blocked: never nag */ }
}
function markSeen(how: "skipped" | "finished") {
  try { localStorage.setItem(TOUR_DONE_KEY, JSON.stringify({ how, at: new Date().toISOString() })); } catch { /* ignore */ }
}

export function TourProvider({ children }: { children: ReactNode }) {
  const [open, setOpen] = useState(false);
  const [spot, setSpot] = useState(false);
  const [session, setSession] = useState(0); // remounts the tour so a replay starts fresh
  const [intro, setIntro] = useState(false);
  const [roleTour, setRoleTour] = useState(false);
  const { loading, user } = useAuth();
  const { pathname } = useLocation();
  const uid = user?.id ?? null;

  // First sign-in of an account on this device: the film plays first, the tour waits until it closes.
  const introChecked = useRef<string | null>(null);
  const introPending = !loading && !!uid && !introSeen(uid);
  useEffect(() => {
    if (loading || !uid || introChecked.current === uid) return;
    if (NO_AUTOSTART.some((p) => pathname.startsWith(p))) return;
    introChecked.current = uid;
    if (introSeen(uid)) return;
    const id = window.setTimeout(() => { setOpen(false); setSpot(false); setIntro(true); }, 500);
    return () => window.clearTimeout(id);
  }, [loading, uid, pathname]);

  // Then that role's own tutorial, once per account on this device.
  const roleChecked = useRef<string | null>(null);
  useEffect(() => {
    if (loading || !uid || intro || introPending || roleChecked.current === uid) return;
    if (NO_AUTOSTART.some((p) => pathname.startsWith(p))) return;
    roleChecked.current = uid;
    if (roleTourSeen(uid)) return;
    const id = window.setTimeout(() => { setOpen(false); setSpot(false); setRoleTour(true); }, 600);
    return () => window.clearTimeout(id);
  }, [loading, uid, intro, introPending, pathname]);

  // Signed out (landing page): the general guided tour, once.
  const autoChecked = useRef(false);
  useEffect(() => {
    if (autoChecked.current || loading || intro || introPending || uid) return;
    if (NO_AUTOSTART.some((p) => pathname.startsWith(p))) return;
    autoChecked.current = true;
    if (seen()) return;
    const onAssistant = pathname.startsWith(ASSISTANT_PATH);
    const id = window.setTimeout(() => { setSession((s) => s + 1); if (onAssistant) setSpot(true); else setOpen(true); }, 700);
    return () => window.clearTimeout(id);
  }, [loading, pathname, intro, introPending, uid]);

  const playIntro = useCallback(() => { setOpen(false); setSpot(false); setIntro(true); }, []);
  const closeIntro = useCallback(() => { if (uid) markIntroSeen(uid); setIntro(false); }, [uid]);
  const startRoleTour = useCallback(() => { setOpen(false); setSpot(false); setIntro(false); setRoleTour(true); }, []);
  const closeRoleTour = useCallback(() => { if (uid) markRoleTourSeen(uid); setRoleTour(false); }, [uid]);

  const start = useCallback(() => { setSpot(false); setSession((s) => s + 1); setOpen(true); }, []);
  const startSpotlight = useCallback(() => { setOpen(false); setSession((s) => s + 1); setSpot(true); }, []);
  const close = useCallback((how: "skipped" | "finished") => { markSeen(how); setOpen(false); }, []);
  const closeSpot = useCallback(() => { markSeen("finished"); setSpot(false); }, []);
  const api = useMemo(() => ({ start, startSpotlight, playIntro, startRoleTour, isOpen: open || spot || intro || roleTour }),
    [start, startSpotlight, playIntro, startRoleTour, open, spot, intro, roleTour]);

  return (
    <TourCtx.Provider value={api}>
      {children}
      {open && <TourDialog key={session} onClose={close} onReal={startSpotlight} />}
      {spot && <Spotlight key={session} onClose={closeSpot} onPractice={start} />}
      {intro && <IntroVideo onClose={closeIntro} />}
      {roleTour && user && <RoleTour role={user.role} onClose={closeRoleTour} />}
    </TourCtx.Provider>
  );
}

const STEPS: { id: string; title: TourKey }[] = [
  { id: "welcome", title: "welcome.title" },
  { id: "ask", title: "ask.title" },
  { id: "agents", title: "agents.title" },
  { id: "approve", title: "approve.title" },
  { id: "cited", title: "cited.title" },
  { id: "done", title: "done.title" },
];

function TourDialog({ onClose, onReal }: { onClose: (how: "skipped" | "finished") => void; onReal: () => void }) {
  const { lang } = useI18n();
  const { user } = useAuth();
  const navigate = useNavigate();
  const t: T = useCallback((key, vars) => tourText(lang, key, vars), [lang]);

  const [step, setStep] = useState(0);
  const [sample, setSample] = useState(0);
  const [sent, setSent] = useState(false);
  const [decision, setDecision] = useState<Decision>("none");
  const dialogRef = useRef<HTMLDivElement>(null);
  const headingRef = useRef<HTMLHeadingElement>(null);
  const sendTimer = useRef<number>();

  const last = STEPS.length - 1;
  const cur = STEPS[step];
  const next = useCallback(() => setStep((s) => Math.min(s + 1, last)), [last]);
  const back = useCallback(() => setStep((s) => Math.max(s - 1, 0)), []);
  const skip = useCallback(() => onClose("skipped"), [onClose]);

  // Remember what had focus, lock page scroll, and give focus back when the tour closes.
  useEffect(() => {
    const before = document.activeElement as HTMLElement | null;
    const overflow = document.body.style.overflow;
    document.body.style.overflow = "hidden";
    return () => {
      document.body.style.overflow = overflow;
      window.clearTimeout(sendTimer.current);
      before?.focus?.();
    };
  }, []);

  // Move focus to the step's heading so screen readers announce each step.
  useEffect(() => { headingRef.current?.focus(); }, [step]);

  // Esc skips; Tab stays inside the dialog.
  useEffect(() => {
    function onKey(e: KeyboardEvent) {
      if (e.key === "Escape") { e.preventDefault(); skip(); return; }
      if (e.key !== "Tab" || !dialogRef.current) return;
      const els = dialogRef.current.querySelectorAll<HTMLElement>('button:not([disabled]), [href], textarea, [tabindex]:not([tabindex="-1"])');
      if (els.length === 0) return;
      const first = els[0], lastEl = els[els.length - 1];
      if (e.shiftKey && (document.activeElement === first || document.activeElement === headingRef.current)) { e.preventDefault(); lastEl.focus(); }
      else if (!e.shiftKey && document.activeElement === lastEl) { e.preventDefault(); first.focus(); }
    }
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [skip]);

  function send() {
    setSent(true);
    sendTimer.current = window.setTimeout(next, 900);
  }
  function pickSample(i: number) { setSample(i); setSent(false); }

  const cta = user?.role === "farmer"
    ? { label: t("done.farmer"), to: "/farmer/claims" }
    : user
      ? { label: t("done.real"), to: ASSISTANT_PATH }
      : { label: t("done.guest"), to: "/login" };

  function finish(go?: string) {
    onClose("finished");
    if (!go) return;
    navigate(go);
    if (go === ASSISTANT_PATH) onReal();
  }

  return (
    <div className="fixed inset-0 z-[100] flex items-end sm:items-center justify-center sm:p-6">
      <div className="absolute inset-0 bg-ink/40 backdrop-blur-[2px]" onClick={skip} aria-hidden />
      <div ref={dialogRef} role="dialog" aria-modal="true" aria-labelledby="tour-title"
        className="relative w-full sm:max-w-lg max-h-[92vh] flex flex-col rounded-t-[1.75rem] sm:rounded-[1.75rem] border border-line bg-paper shadow-lift">

        {/* Header: progress and Skip, on every step */}
        <div className="flex items-center justify-between gap-3 px-5 pt-4">
          <div className="flex items-center gap-2">
            <span className="px-2 py-0.5 rounded-full bg-accent-soft text-accent-dark text-[10px] font-bold uppercase tracking-widest">{t("tour.badge")}</span>
            <span className="text-ink-muted text-xs">{t("tour.stepOf", { n: step + 1, total: STEPS.length })}</span>
          </div>
          {step < last && (
            <button type="button" onClick={skip} className="text-ink-muted hover:text-ink text-xs font-semibold">{t("tour.skip")}</button>
          )}
        </div>
        <div className="flex gap-1 px-5 pt-3" aria-hidden>
          {STEPS.map((s, i) => (
            <span key={s.id} className={`h-1 flex-1 rounded-full transition-colors ${i <= step ? "bg-accent" : "bg-line"}`} />
          ))}
        </div>

        {/* Body */}
        <div className="flex-1 overflow-y-auto px-5 pt-4 pb-2">
          <h2 id="tour-title" ref={headingRef} tabIndex={-1} className="text-ink text-xl mb-3 focus:outline-none">
            {t(cur.title)}
          </h2>
          {cur.id === "welcome" && <WelcomeStep t={t} />}
          {cur.id === "ask" && <AskStep t={t} sample={sample} setSample={pickSample} sent={sent} onSend={send} />}
          {cur.id === "agents" && <AgentsStep t={t} />}
          {cur.id === "approve" && <ApproveStep t={t} decision={decision} setDecision={setDecision} />}
          {cur.id === "cited" && <CitedStep t={t} />}
          {cur.id === "done" && <DoneStep t={t} />}
          {cur.id !== "welcome" && cur.id !== "done" && (
            <p className="mt-3 text-[11px] text-ink-faint">{t("tour.demo")}</p>
          )}
        </div>

        {/* Footer */}
        <div className="flex items-center justify-between gap-3 px-5 py-4 border-t border-line">
          {step > 0
            ? <button type="button" onClick={back} className="px-4 py-2 rounded-full text-ink-soft font-semibold text-sm hover:text-ink">{t("tour.back")}</button>
            : <span />}
          {step < last ? (
            <button type="button" onClick={next} className="px-5 py-2 rounded-full bg-ink text-white font-semibold text-sm hover:bg-ink-soft transition shadow-sm">
              {t("tour.next")} →
            </button>
          ) : (
            <div className="flex flex-wrap justify-end gap-2">
              <button type="button" onClick={() => finish()} className="px-4 py-2 rounded-full border border-line-strong text-ink font-semibold text-sm hover:bg-sunken">{t("tour.finish")}</button>
              <button type="button" onClick={() => finish(cta.to)} className="px-5 py-2 rounded-full bg-accent text-white font-semibold text-sm hover:bg-accent-dark transition shadow-sm">{cta.label} →</button>
            </div>
          )}
        </div>
      </div>
    </div>
  );
}

/** The Navbar button that replays the intro film. */
export function VideoButton() {
  const { playIntro } = useTour();
  return (
    <button type="button" onClick={playIntro} title="Watch the 90-second ClaimPilot film" aria-label="Watch the ClaimPilot film"
      className="inline-flex items-center gap-1.5 h-9 px-2.5 sm:px-3 rounded-full border border-line-strong bg-surface text-ink-soft hover:text-ink hover:border-accent transition text-xs font-semibold">
      <span className="grid place-items-center h-5 w-5 rounded-full bg-accent-soft text-accent-dark text-[10px]" aria-hidden>▶</span>
      <span className="hidden sm:inline">Video</span>
    </button>
  );
}

/** The Navbar button that replays the tour. */
export function TourButton() {
  const { start, startSpotlight, startRoleTour } = useTour();
  const { lang } = useI18n();
  const { user } = useAuth();
  const { pathname } = useLocation();
  const onAssistant = pathname.startsWith(ASSISTANT_PATH);
  return (
    <button type="button" onClick={onAssistant ? startSpotlight : user ? startRoleTour : start} title={tourText(lang, "tour.helpTitle")} aria-label={tourText(lang, "tour.helpTitle")}
      className="inline-flex items-center gap-1.5 h-9 px-2.5 sm:px-3 rounded-full border border-line-strong bg-surface text-ink-soft hover:text-ink hover:border-accent transition text-xs font-semibold">
      <span className="grid place-items-center h-5 w-5 rounded-full bg-accent-soft text-accent-dark text-[11px] font-bold" aria-hidden>?</span>
      <span className="hidden sm:inline">{tourText(lang, "tour.help")}</span>
    </button>
  );
}
