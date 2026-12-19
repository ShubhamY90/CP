/**
 * Floating ClaimPilot chat: a round button in the bottom-right corner of every signed-in page.
 *
 * It answers questions (cited, from the scheme documents) and operates the site:
 * - read actions (open a page or claim, filter claims, search farmers, open a prefilled form) run at once;
 * - write actions (put a claim on hold, send it back to review, send an investigation's proposals to the
 *   claims queue) show a Confirm step first, and the server re-checks the role and the claim's state.
 * Nothing here approves, rejects or pays: that stays in the claims queue, with the four-eyes rule.
 * Farmers and auditors get scheme answers and navigation only.
 */
import { useEffect, useRef, useState } from "react";
import { Link, useLocation, useNavigate } from "react-router-dom";
import { useAuth } from "../../hooks/useAuth";
import { askClaimPilot, executeAction, pendingRequest, type Citation, type RequestRun, type SiteAction } from "../../api/agents";

type Pending = "open" | "running" | "done" | "cancelled";
type Msg =
  | { from: "user"; text: string }
  | { from: "bot"; text: string; citations?: Citation[]; note?: string; runId?: string; did?: string;
      links?: SiteAction[]; write?: SiteAction; state?: Pending; error?: boolean };

const SAMPLES: Record<string, string[]> = {
  staff: [
    "Heavy rain hit Nagpur on 13 Sep 2026. Which farms qualify?",
    "Show claims waiting for approval",
    "Find farmer Patil",
    "What happens when rainfall crosses Strike 2 under RWBCIS?",
  ],
  auditor: [
    "Show claims on hold",
    "Open the audit log",
    "What happens when rainfall crosses Strike 2 under RWBCIS?",
  ],
  farmer: [
    "Show my claims",
    "Open my bank details",
    "What premium does a farmer pay for a kharif oilseed crop under PMFBY?",
  ],
};

function toMessage(run: RequestRun): Msg {
  const actions = run.actions ?? [];
  const links = actions.filter((a) => a.kind === "read" && !a.auto);
  const write = actions.find((a) => a.kind === "write");
  if (run.clarification) return { from: "bot", text: run.clarification, links };
  if (run.refusal) return { from: "bot", text: run.refusal, links };
  const a = run.answer;
  const parts = [a?.summary, a?.unanswerable ? "The indexed documents don't cover this question." : a?.text]
    .filter((p): p is string => !!p && !!p.trim());
  const proposed = run.compliance?.needs_human ?? 0;
  return {
    from: "bot",
    text: parts.join("\n\n") || "I couldn't find an answer to that.",
    citations: run.citations,
    note: run.status === "awaiting_human" && proposed > 0
      ? `${proposed} claim(s) need a person's decision before they reach the claims queue.`
      : a?.note,
    runId: run.status === "awaiting_human" ? run.id : undefined,
    links, write, state: write ? "open" : undefined,
  };
}

export default function ChatBubble() {
  const { user } = useAuth();
  const { pathname } = useLocation();
  const navigate = useNavigate();
  const [open, setOpen] = useState(false);
  const [busy, setBusy] = useState(false);
  const [input, setInput] = useState("");
  const [msgs, setMsgs] = useState<Msg[]>([]);
  // When the agent asked a question ("Which district?"), the next message answers it.
  const [pending, setPending] = useState<string | null>(null);
  const end = useRef<HTMLDivElement>(null);

  useEffect(() => { end.current?.scrollIntoView({ behavior: "smooth" }); }, [msgs, busy]);

  if (!user || pathname.startsWith("/insurer/assistant")) return null;
  const staff = user.role === "insurer" || user.role === "admin";
  const samples = SAMPLES[staff ? "staff" : user.role === "auditor" ? "auditor" : "farmer"];

  const patch = (i: number, m: Partial<Extract<Msg, { from: "bot" }>>) =>
    setMsgs((all) => all.map((x, j) => (j === i && x.from === "bot" ? { ...x, ...m } : x)));

  async function send(text: string) {
    const q = text.trim();
    if (!q || busy) return;
    setInput("");
    setMsgs((m) => [...m, { from: "user", text: q }]);
    setBusy(true);
    try {
      const run = await askClaimPilot(q, pending);
      setPending(pendingRequest(run));
      const msg = toMessage(run);
      const go = (run.actions ?? []).find((a) => a.kind === "read" && a.auto && a.path);
      if (go?.path && msg.from === "bot") {
        msg.did = go.label;
        navigate(go.path);
      }
      setMsgs((m) => [...m, msg]);
    } catch (e) {
      setMsgs((m) => [...m, { from: "bot", text: e instanceof Error ? e.message : "Something went wrong. Try again.", error: true }]);
    } finally {
      setBusy(false);
    }
  }

  async function confirm(i: number, a: SiteAction) {
    patch(i, { state: "running" });
    try {
      const r = await executeAction(a);
      patch(i, { state: "done" });
      setMsgs((m) => [...m, { from: "bot", text: r.message, did: r.path ? "Opened the claims page" : undefined }]);
      if (r.path) navigate(r.path);
    } catch (e) {
      patch(i, { state: "open" });
      setMsgs((m) => [...m, { from: "bot", text: e instanceof Error ? e.message : "That didn't work. Nothing changed.", error: true }]);
    }
  }

  function cancel(i: number) {
    patch(i, { state: "cancelled" });
    setMsgs((m) => [...m, { from: "bot", text: "Cancelled. Nothing changed." }]);
  }

  return (
    <div className="fixed bottom-5 right-5 z-[90] flex flex-col items-end gap-3" data-tour="chat-bubble">
      {open && (
        <div role="dialog" aria-label="ClaimPilot chat"
          className="w-[min(380px,calc(100vw-2.5rem))] h-[min(560px,calc(100vh-7rem))] bg-surface border border-line rounded-2xl shadow-2xl flex flex-col overflow-hidden">
          <div className="flex items-center justify-between px-4 py-3 bg-accent text-white">
            <div>
              <p className="font-semibold text-sm">Ask ClaimPilot</p>
              <p className="text-[11px] opacity-80">{staff ? "Ask, investigate, or tell me what to open" : "Ask about the rules, or tell me what to open"}</p>
            </div>
            <button onClick={() => setOpen(false)} aria-label="Close chat" className="text-xl leading-none px-1 hover:opacity-80">×</button>
          </div>

          <div className="flex-1 overflow-y-auto px-3 py-3 space-y-3 text-sm">
            {msgs.length === 0 && (
              <div className="space-y-2">
                <p className="text-ink-muted text-xs">
                  Ask in plain English, or say what to do, like “show claims on hold”. Answers quote their source.
                  {staff && " Anything that changes a claim asks you to confirm first."}
                </p>
                {samples.map((s) => (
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
                  m.from === "user" ? "bg-accent text-white rounded-br-sm" : m.error ? "bg-red-50 text-red-700 rounded-bl-sm" : "bg-sunken text-ink rounded-bl-sm"}`}>
                  {m.text}
                  {m.from === "bot" && m.did && <p className="mt-1 text-[11px] text-ink-muted">✓ {m.did}</p>}
                  {m.from === "bot" && m.note && <p className="mt-2 text-xs text-amber-700">{m.note}</p>}
                  {m.from === "bot" && m.links?.map((a) => (
                    <button key={a.label} onClick={() => a.path && navigate(a.path)}
                      className="mt-2 mr-2 inline-block text-xs px-3 py-1 rounded-full border border-accent text-accent hover:bg-accent hover:text-white">
                      {a.label}
                    </button>
                  ))}
                  {m.from === "bot" && m.write && (
                    <div className="mt-2 rounded-xl border border-amber-300 bg-amber-50 p-2.5 text-xs text-ink space-y-2" data-tour="chat-confirm">
                      <p className="font-semibold text-amber-800">Needs your confirmation</p>
                      <p>{m.write.confirm}</p>
                      {m.state === "open" && (
                        <div className="flex gap-2">
                          <button onClick={() => confirm(i, m.write!)}
                            className="px-3 py-1 rounded-full bg-accent text-white font-semibold">Confirm</button>
                          <button onClick={() => cancel(i)}
                            className="px-3 py-1 rounded-full border border-line-strong text-ink-soft">Cancel</button>
                        </div>
                      )}
                      {m.state === "running" && <p className="text-ink-muted">Working…</p>}
                      {m.state === "done" && <p className="text-green-700">✓ Done</p>}
                      {m.state === "cancelled" && <p className="text-ink-muted">Cancelled</p>}
                    </div>
                  )}
                  {m.from === "bot" && m.runId && (
                    <Link to="/insurer/assistant" className="mt-2 block text-xs text-accent underline">See the full run on Ask ClaimPilot</Link>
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
              placeholder="Ask, or say what to open…" aria-label="Your message"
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
