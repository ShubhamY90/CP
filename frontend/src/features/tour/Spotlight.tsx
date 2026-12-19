/**
 * Spotlight tour on the real Ask ClaimPilot page (/insurer/assistant).
 *
 * It rings each `data-tour` anchor in turn and explains it in a small card. The page stays fully
 * usable underneath (the overlay ignores clicks), so the visitor can send a real request. Anchors
 * that only exist after a run (plan, trace, grounding, approve, citations) are waited for: the card
 * asks for a request and the tour carries on by itself when they appear.
 */
import { useCallback, useEffect, useLayoutEffect, useRef, useState } from "react";
import { useI18n } from "../../i18n";
import { tourText, TourKey } from "./strings";

export const SPOT_STEPS = [
  "request-box", "sample-requests", "agent-plan", "agent-trace", "grounding", "approve-button", "citations",
] as const;
type Anchor = (typeof SPOT_STEPS)[number];

const find = (a: Anchor) => document.querySelector<HTMLElement>(`[data-tour="${a}"]`);
const reducedMotion = () => window.matchMedia?.("(prefers-reduced-motion: reduce)").matches;

/** Steps that are on the page right now, in tour order. */
function present(): Anchor[] { return SPOT_STEPS.filter((a) => find(a)); }

export function Spotlight({ onClose, onPractice }: { onClose: () => void; onPractice: () => void }) {
  const { lang } = useI18n();
  const t = useCallback((k: TourKey) => tourText(lang, k), [lang]);
  const [i, setI] = useState(0);            // index into SPOT_STEPS
  const [rect, setRect] = useState<DOMRect | null>(null);
  const [, setTick] = useState(0);          // re-render when anchors appear or go
  const cardRef = useRef<HTMLDivElement>(null);
  const [cardH, setCardH] = useState(180);

  const anchor = SPOT_STEPS[i];
  const el = find(anchor);
  const nothingHere = present().length === 0;
  const runShown = !!find("agent-plan"); // the run-only anchors exist once an answer is on screen
  const waiting = !el && !nothingHere && !runShown;
  const laterPresent = () => SPOT_STEPS.slice(i + 1).findIndex((a) => find(a));

  // Poll for anchors: they appear when a run comes back, and vanish when a new request starts.
  useEffect(() => {
    const id = window.setInterval(() => setTick((n) => n + 1), 400);
    return () => window.clearInterval(id);
  }, []);

  // With a run on screen, step over anchors this kind of answer doesn't have
  // (a policy question has no approval, for instance).
  useEffect(() => {
    if (el || !runShown) return;
    const later = laterPresent();
    if (later >= 0) { setI(i + 1 + later); return; }
    for (let j = i - 1; j >= 0; j--) if (find(SPOT_STEPS[j])) { setI(j); return; }
  });

  // Bring the anchor into view when the step changes or it first appears.
  const shown = useRef<string | null>(null);
  useEffect(() => {
    if (!el || shown.current === anchor) return;
    shown.current = anchor;
    el.scrollIntoView({ block: "center", behavior: reducedMotion() ? "auto" : "smooth" });
  });

  // Follow the anchor as the page scrolls, resizes or re-lays out.
  useLayoutEffect(() => {
    let raf = 0;
    const update = () => {
      const e = find(anchor);
      setRect(e ? e.getBoundingClientRect() : null);
      if (cardRef.current) setCardH(cardRef.current.offsetHeight);
      raf = window.requestAnimationFrame(update);
    };
    update();
    return () => window.cancelAnimationFrame(raf);
  }, [anchor]);

  const last = !!el && runShown && laterPresent() < 0;
  const next = () => {
    if (last) { onClose(); return; }
    const later = laterPresent();
    setI(runShown && later >= 0 ? i + 1 + later : Math.min(i + 1, SPOT_STEPS.length - 1));
  };
  const back = () => {
    // Back to the previous anchor that is on the page.
    for (let j = i - 1; j >= 0; j--) if (find(SPOT_STEPS[j])) { setI(j); return; }
  };

  useEffect(() => {
    const onKey = (e: KeyboardEvent) => { if (e.key === "Escape") onClose(); };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [onClose]);

  const titleKey = (nothingHere ? "spot.none.title" : waiting ? "spot.wait.title" : `spot.${anchor}.title`) as TourKey;
  const bodyKey = (nothingHere ? "spot.none.body" : waiting ? "spot.wait.body" : `spot.${anchor}.body`) as TourKey;
  const stepNo = SPOT_STEPS.indexOf(anchor) + 1;

  // Card placement: under the anchor if it fits, else above it, else pinned to the bottom.
  const pad = 10;
  const vw = window.innerWidth, vh = window.innerHeight;
  const mobile = vw < 640;
  let cardStyle: React.CSSProperties;
  if (mobile) {
    cardStyle = { left: 12, right: 12, bottom: 12 };
  } else if (!rect) {
    cardStyle = { left: "50%", transform: "translateX(-50%)", bottom: 24, width: 420 };
  } else {
    const width = Math.min(360, vw - 24);
    const left = Math.max(12, Math.min(rect.left, vw - width - 12));
    const below = rect.bottom + pad + cardH < vh;
    const above = rect.top - pad - cardH > 0;
    cardStyle = below ? { left, top: rect.bottom + pad, width }
      : above ? { left, top: rect.top - pad - cardH, width }
      : { left, bottom: 12, width };
  }

  return (
    <div className="fixed inset-0 z-[100] pointer-events-none" aria-live="polite">
      {/* Dim everything but the anchor; clicks pass through so the page stays usable. */}
      {rect && !waiting ? (
        <div className="absolute rounded-2xl ring-4 ring-accent transition-all duration-200"
          style={{ left: rect.left - 6, top: rect.top - 6, width: rect.width + 12, height: rect.height + 12, boxShadow: "0 0 0 9999px rgba(38,42,59,0.35)" }} />
      ) : (
        <div className="absolute inset-0 bg-ink/20" />
      )}

      <div ref={cardRef} role="dialog" aria-labelledby="spot-title"
        className="pointer-events-auto absolute rounded-2xl border border-line bg-paper shadow-lift p-4 space-y-2" style={cardStyle}>
        <div className="flex items-center justify-between gap-2">
          <span className="text-[10px] font-bold uppercase tracking-widest text-accent-dark">
            {t("spot.badge")}{!nothingHere && !waiting ? ` · ${stepNo}/${SPOT_STEPS.length}` : ""}
          </span>
          <button type="button" onClick={onClose} className="text-ink-muted hover:text-ink text-xs font-semibold">{t("tour.skip")}</button>
        </div>
        <p id="spot-title" className="text-ink font-bold">{t(titleKey)}</p>
        <p className="text-ink-soft text-sm leading-snug">{t(bodyKey)}</p>
        {waiting && <p className="text-accent text-xs animate-pulse">…</p>}
        <div className="flex items-center justify-between gap-2 pt-1">
          <button type="button" onClick={onPractice} className="text-xs font-semibold text-accent hover:underline">{t("spot.practice")}</button>
          <div className="flex gap-2">
            {i > 0 && !nothingHere && (
              <button type="button" onClick={back} className="px-3 py-1.5 rounded-full text-ink-soft text-sm font-semibold hover:text-ink">{t("tour.back")}</button>
            )}
            {nothingHere ? (
              <button type="button" onClick={onClose} className="px-4 py-1.5 rounded-full bg-ink text-white text-sm font-semibold">{t("tour.finish")}</button>
            ) : !waiting && (
              <button type="button" onClick={next} className="px-4 py-1.5 rounded-full bg-ink text-white text-sm font-semibold hover:bg-ink-soft">
                {last ? t("tour.finish") : `${t("tour.next")} →`}
              </button>
            )}
          </div>
        </div>
      </div>
    </div>
  );
}
