/**
 * Farmer notification bell — shows a red dot when there are unread updates,
 * opens a dropdown listing every notable claim status change.
 * Only rendered for the farmer role; derives everything from claim history,
 * no external service required.
 */
import { useEffect, useRef, useState } from "react";
import { useNavigate } from "react-router-dom";
import { getMyNotifications, FarmerNotification } from "../../api/farmerClaims";

const fmt = (iso: string) =>
  new Date(iso).toLocaleString("en-IN", { dateStyle: "medium", timeStyle: "short" });

export default function NotificationBell() {
  const [open, setOpen] = useState(false);
  const [notifications, setNotifications] = useState<FarmerNotification[]>([]);
  const [unread, setUnread] = useState(0);
  const [loading, setLoading] = useState(true);
  const ref = useRef<HTMLDivElement>(null);
  const navigate = useNavigate();

  // Fetch on mount and every 60 s
  useEffect(() => {
    function fetch() {
      getMyNotifications()
        .then((r) => {
          setNotifications(r.notifications);
          setUnread(r.unread_count);
        })
        .catch(() => undefined)
        .finally(() => setLoading(false));
    }
    fetch();
    const id = setInterval(fetch, 60_000);
    return () => clearInterval(id);
  }, []);

  // Close on outside click
  useEffect(() => {
    function onOutside(e: MouseEvent) {
      if (ref.current && !ref.current.contains(e.target as Node)) setOpen(false);
    }
    document.addEventListener("mousedown", onOutside);
    return () => document.removeEventListener("mousedown", onOutside);
  }, []);

  function handleOpen() {
    setOpen((v) => !v);
    // Reset unread dot when opened
    if (!open) setUnread(0);
  }

  function goToClaim(claimId: string) {
    setOpen(false);
    navigate(`/farmer/claims/${claimId}`);
  }

  return (
    <div className="relative" ref={ref}>
      {/* Bell button */}
      <button
        onClick={handleOpen}
        aria-label="Notifications"
        className="relative flex items-center justify-center w-9 h-9 rounded-full hover:bg-sunken transition"
      >
        <svg className="w-5 h-5 text-ink-soft" fill="none" viewBox="0 0 24 24" stroke="currentColor" strokeWidth={1.8}>
          <path strokeLinecap="round" strokeLinejoin="round"
            d="M15 17h5l-1.405-1.405A2.032 2.032 0 0118 14.158V11a6 6 0 10-12 0v3.159c0 .538-.214 1.055-.595 1.436L4 17h5m6 0v1a3 3 0 11-6 0v-1m6 0H9" />
        </svg>
        {unread > 0 && (
          <span className="absolute top-1 right-1 flex h-4 w-4 items-center justify-center rounded-full bg-red-500 text-white text-[9px] font-bold leading-none">
            {unread > 9 ? "9+" : unread}
          </span>
        )}
      </button>

      {/* Dropdown */}
      {open && (
        <div className="absolute right-0 mt-2 w-80 bg-surface border border-line rounded-2xl shadow-card z-50 overflow-hidden">
          <div className="px-4 py-3 border-b border-line flex items-center justify-between">
            <span className="text-sm font-semibold text-ink">Notifications</span>
            {notifications.length > 0 && (
              <span className="text-xs text-ink-muted">{notifications.length} total</span>
            )}
          </div>

          <div className="max-h-80 overflow-y-auto divide-y divide-line">
            {loading && (
              <p className="px-4 py-6 text-sm text-ink-muted text-center">Loading…</p>
            )}
            {!loading && notifications.length === 0 && (
              <p className="px-4 py-6 text-sm text-ink-muted text-center">No updates yet.</p>
            )}
            {notifications.map((n) => (
              <button
                key={n.id}
                onClick={() => goToClaim(n.claim_id)}
                className="w-full text-left px-4 py-3 hover:bg-sunken/60 transition group"
              >
                <div className="flex items-start gap-2.5">
                  <span className="text-lg leading-none mt-0.5">{n.icon}</span>
                  <div className="flex-1 min-w-0">
                    <p className={`text-sm font-medium leading-snug ${n.is_terminal ? "text-ink-soft" : "text-ink"}`}>
                      {n.title}
                    </p>
                    {n.detail && (
                      <p className="text-xs text-ink-muted mt-0.5 line-clamp-2">{n.detail}</p>
                    )}
                    <div className="flex items-center gap-2 mt-1">
                      <span className="text-[10px] font-mono text-ink-faint">{n.claim_id.slice(0, 12)}…</span>
                      {n.is_recent && !n.is_terminal && (
                        <span className="inline-block w-1.5 h-1.5 rounded-full bg-accent" />
                      )}
                    </div>
                    <p className="text-[10px] text-ink-faint mt-0.5">{fmt(n.at)}</p>
                  </div>
                </div>
              </button>
            ))}
          </div>

          {notifications.length > 0 && (
            <div className="px-4 py-2.5 border-t border-line">
              <button
                onClick={() => { setOpen(false); navigate("/farmer/claims"); }}
                className="text-xs text-accent hover:underline font-medium"
              >
                View all claims →
              </button>
            </div>
          )}
        </div>
      )}
    </div>
  );
}
