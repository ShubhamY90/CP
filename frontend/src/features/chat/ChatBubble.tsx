/**
 * Floating ClaimPilot chat: a round button in the bottom-right corner of every signed-in page.
 *
 * Insurers and admins get the full request agent (investigations, explanations, cited answers);
 * proposed claims are reviewed on the Ask ClaimPilot page, never approved from here.
 * Farmers and auditors get cited answers from the scheme documents only (POST /agents/ask).
 */
import { useEffect, useRef, useState } from "react";
import { Link, useLocation } from "react-router-dom";
import { useAuth } from "../../hooks/useAuth";
import { askClaimPilot, type Citation, type RequestRun } from "../../api/agents";

type Msg =
  | { from: "user"; text: string }
  | { from: "bot"; text: string; citations?: Citation[]; note?: string; runId?: string };

const SAMPLES: Record<string, string[]> = {
  staff: [
    "Heavy rain hit Nagpur on 13 Sep 2026. Which farms qualify?",
    "What happens when rainfall crosses Strike 2 under RWBCIS?",
  ],
  other: [
    "What happens when rainfall crosses Strike 2 under RWBCIS?",
    "What premium does a farmer pay for a kharif oilseed crop under PMFBY?",
  ],
};

function toMessage(run: RequestRun): Msg {
  if (run.clarification) return { from: "bot", text: run.clarification };
  if (run.refusal) return { from: "bot", text: run.refusal };
  const a = run.answer;
  const parts = [a?.summary, a?.unanswerable ? "The indexed documents don't cover this question." : a?.text]
    .filter((p): p is string => !!p && !!p.trim());
  const proposed = run.compliance?.needs_human ?? 0;
  return {
    from: "bot",
    text: parts.join("\n\n") || "I couldn't find an answer to that.",
    citations: run.citations,
    note: run.status === "awaiting_human" && proposed > 0
      ? `${proposed} claim(s) are waiting for a person to approve. Review them on the Ask ClaimPilot page.`
      : undefined,
    runId: run.status === "awaiting_human" ? run.id : undefined,
  };
}

export default function ChatBubble() {
  const { user } = useAuth();
  const { pathname } = useLocation();
  const [open, setOpen] = useState(false);
  const [busy, setBusy] = useState(false);
  const [input, setInput] = useState("");
  const [msgs, setMsgs] = useState<Msg[]>([]);
  const end = useRef<HTMLDivElement>(null);

  useEffect(() => { end.current?.scrollIntoView({ behavior: "smooth" }); }, [msgs, busy]);

  if (!user || pathname.startsWith("/insurer/assistant")) return null;
  const staff = user.role === "insurer" || user.role === "admin";

  async function send(text: string) {
    const q = text.trim();
    if (!q || busy) return;
    setInput("");
    setMsgs((m) => [...m, { from: "user", text: q }]);
    setBusy(true);
    try {
      const run = await askClaimPilot(q);
      setMsgs((m) => [...m, toMessage(run)]);
    } catch (e) {
      setMsgs((m) => [...m, { from: "bot", text: e instanceof Error ? e.message : "Something went wrong. Try again." }]);
    } finally {
      setBusy(false);
    }
  }

  return (
    <div className="fixed bottom-5 right-5 z-[90] flex flex-col items-end gap-3" data-tour="chat-bubble">
      {open && (
        <div role="dialog" aria-label="ClaimPilot chat"
          className="w-[min(380px,calc(100vw-2.5rem))] h-[min(540px,calc(100vh-7rem))] bg-surface border border-line rounded-2xl shadow-2xl flex flex-col overflow-hidden">
          <div className="flex items-center justify-between px-4 py-3 bg-accent text-white">
            <div>
              <p className="font-semibold text-sm">Ask ClaimPilot</p>
              <p className="text-[11px] opacity-80">{staff ? "Investigations, claims and scheme rules" : "Answers from the RWBCIS and PMFBY rules"}</p>
            </div>
            <button onClick={() => setOpen(false)} aria-label="Close chat" className="text-xl leading-none px-1 hover:opacity-80">×</button>
          </div>

          <div className="flex-1 overflow-y-auto px-3 py-3 space-y-3 text-sm">
            {msgs.length === 0 && (
              <div className="space-y-2">
                <p className="text-ink-muted text-xs">Ask in plain English. Every answer quotes the document it comes from.</p>
                {SAMPLES[staff ? "staff" : "other"].map((s) => (
                  <button key={s} onClick={() => send(s)}
                    className="block w-full text-left text-xs px-3 py-2 rounded-xl border border-line bg-sunken/60 text-ink-soft hover:border-accent">
                    {s}
                  </button>
                ))}
              </div>
            )}
            {msgs.map((m, i) => (
              <div key={i} className={m.from === "user" ? "flex justify-end" : "flex justify-start"}>
                <div className={`max-w-[88%] rounded-2xl px-3 py-2 whitespace-pre-wrap ${
                  m.from === "user" ? "bg-accent text-white rounded-br-sm" : "bg-sunken text-ink rounded-bl-sm"}`}>
                  {m.text}
                  {m.from === "bot" && m.note && <p className="mt-2 text-xs text-amber-700">{m.note}</p>}
                  {m.from === "bot" && m.runId && (
                    <Link to="/insurer/assistant" className="mt-1 inline-block text-xs text-accent underline">Open Ask ClaimPilot</Link>
                  )}
                  {m.from === "bot" && m.citations && m.citations.length > 0 && (
                    <ol className="mt-2 space-y-1 text-[11px] text-ink-muted list-decimal pl-4">
                      {m.citations.map((c) => (
                        <li key={c.chunk_id} title={c.text}>
                          {c.title}{c.section ? `, para ${c.section}` : ""}{c.page ? `, page ${c.page}` : ""}
                        </li>
                      ))}
                    </ol>
                  )}
                </div>
              </div>
            ))}
            {busy && <div className="text-xs text-ink-muted">ClaimPilot is working…</div>}
            <div ref={end} />
          </div>

          <form onSubmit={(e) => { e.preventDefault(); send(input); }} className="border-t border-line p-2 flex gap-2">
            <input value={input} onChange={(e) => setInput(e.target.value)} maxLength={2000}
              placeholder="Type your question…" aria-label="Your question"
              className="flex-1 bg-paper border border-line rounded-full px-3 py-2 text-sm text-ink placeholder-gray-500" />
            <button type="submit" disabled={busy || !input.trim()}
              className="px-4 py-2 rounded-full bg-accent text-white text-sm font-semibold disabled:opacity-40">Send</button>
          </form>
        </div>
      )}

      <button onClick={() => setOpen((o) => !o)} aria-label={open ? "Close ClaimPilot chat" : "Open ClaimPilot chat"}
        className="w-14 h-14 rounded-full bg-accent text-white shadow-xl flex items-center justify-center hover:scale-105 transition">
        {open ? (
          <span className="text-2xl leading-none">×</span>
        ) : (
          <svg viewBox="0 0 24 24" className="w-7 h-7" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true">
            <path d="M21 12a8 8 0 0 1-11.6 7.1L4 20l1-4.6A8 8 0 1 1 21 12z" />
            <path d="M8.5 11h.01M12 11h.01M15.5 11h.01" />
          </svg>
        )}
      </button>
    </div>
  );
}
