/** A short tutorial for the signed-in role: what this login is for, and where to do each part of the job. */
import { useEffect, useState } from "react";
import { useNavigate } from "react-router-dom";
import { guideFor } from "../shared/roleGuide";
import type { UserRole } from "../../api/auth";

const KEY = "claimpilot.roletour.v1.seen";
function seenList(): string[] {
  try { return JSON.parse(localStorage.getItem(KEY) ?? "[]"); } catch { return ["*"]; }
}
export const roleTourSeen = (uid: string) => { const s = seenList(); return s.includes("*") || s.includes(uid); };
export const markRoleTourSeen = (uid: string) => {
  try { localStorage.setItem(KEY, JSON.stringify([...new Set([...seenList(), uid])])); } catch { /* ignore */ }
};

export default function RoleTour({ role, onClose }: { role: UserRole; onClose: () => void }) {
  const g = guideFor(role);
  const navigate = useNavigate();
  const [i, setI] = useState(0);
  useEffect(() => {
    const onKey = (e: KeyboardEvent) => { if (e.key === "Escape") onClose(); };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [onClose]);
  if (!g) return null;
  const step = g.steps[i];
  const last = i === g.steps.length - 1;

  return (
    <div role="dialog" aria-modal="true" aria-label={`${g.title} tutorial`} className="fixed inset-0 z-[110] bg-black/50 backdrop-blur-sm flex items-center justify-center p-4">
      <div className="w-full max-w-lg bg-surface rounded-3xl shadow-2xl border border-line overflow-hidden">
        <div className="px-6 pt-5 pb-4 bg-ink text-white">
          <p className="text-[11px] uppercase tracking-[0.3em] opacity-60">{g.icon} {g.title} login · step {i + 1} of {g.steps.length}</p>
          <h2 className="mt-1 text-xl font-bold">{step.title}</h2>
        </div>
        <div className="px-6 py-5 space-y-4">
          <p className="text-ink-soft leading-relaxed">{step.body}</p>
          {step.to && (
            <button onClick={() => { navigate(step.to!); if (last) onClose(); }}
              className="text-sm font-semibold text-accent hover:underline">→ {step.cta ?? "Show me"}</button>
          )}
          <div className="flex items-center justify-between pt-2">
            <div className="flex gap-1.5">{g.steps.map((_, k) => <span key={k} className={`h-1.5 rounded-full transition-all ${k === i ? "w-6 bg-accent" : "w-1.5 bg-line-strong"}`} />)}</div>
            <div className="flex gap-2">
              <button onClick={onClose} className="px-4 py-2 rounded-full text-sm text-ink-muted hover:text-ink">Skip</button>
              {i > 0 && <button onClick={() => setI(i - 1)} className="px-4 py-2 rounded-full border border-line text-sm text-ink-soft">Back</button>}
              <button onClick={() => (last ? onClose() : setI(i + 1))} className="px-5 py-2 rounded-full bg-accent text-white text-sm font-semibold">{last ? "Done" : "Next"}</button>
            </div>
          </div>
        </div>
      </div>
    </div>
  );
}
