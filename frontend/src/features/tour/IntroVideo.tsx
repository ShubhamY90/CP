/**
 * The silent ClaimPilot film: one request followed through the agents, then approval, evals and deployment.
 * Plays once on each account's first sign-in (before the guided tour), and again from the Video button.
 */
import { useEffect, useRef } from "react";
import Logo from "../shared/Logo";

export const INTRO_SRC = "/intro/claimpilot-intro.mp4";
const POSTER = "/intro/claimpilot-intro.jpg";
const KEY = "claimpilot.intro.v1.seen";

function seenBy(): string[] {
  try { return JSON.parse(localStorage.getItem(KEY) ?? "[]"); } catch { return ["*"]; /* storage blocked: never nag */ }
}
export function introSeen(uid: string): boolean {
  const s = seenBy();
  return s.includes("*") || s.includes(uid);
}
export function markIntroSeen(uid: string) {
  try { localStorage.setItem(KEY, JSON.stringify([...new Set([...seenBy(), uid])])); } catch { /* ignore */ }
}

export default function IntroVideo({ onClose }: { onClose: () => void }) {
  const ref = useRef<HTMLVideoElement>(null);
  const skip = useRef<HTMLButtonElement>(null);
  useEffect(() => {
    skip.current?.focus();
    const onKey = (e: KeyboardEvent) => { if (e.key === "Escape") onClose(); };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [onClose]);

  return (
    <div role="dialog" aria-modal="true" aria-label="ClaimPilot in 90 seconds"
      className="fixed inset-0 z-[120] bg-black/90 backdrop-blur-sm flex flex-col items-center justify-center p-4 sm:p-8">
      <div className="w-full max-w-6xl flex items-center justify-between mb-3 text-white">
        <div className="flex items-center gap-3">
          <Logo size={40} />
          <div>
          <p className="text-[11px] font-semibold uppercase tracking-[0.3em] text-teal-300">Welcome to ClaimPilot</p>
          <p className="text-lg font-semibold">How one request flows through the agents · 90 seconds, no sound</p>
          </div>
        </div>
        <button ref={skip} onClick={onClose}
          className="px-5 py-2 rounded-full bg-white/10 border border-white/20 hover:bg-white/20 text-sm font-semibold">
          Skip
        </button>
      </div>
      <video ref={ref} src={INTRO_SRC} poster={POSTER} autoPlay muted playsInline controls onEnded={onClose}
        className="w-full max-w-6xl aspect-video rounded-2xl shadow-2xl bg-black" />
      <p className="mt-3 text-xs text-white/60">You can watch it again any time from the Video button at the top.</p>
    </div>
  );
}
