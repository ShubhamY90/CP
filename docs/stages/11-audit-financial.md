# Stage 11: audit-financial
Status: ✅ Audit console built. Financial export not started.

## What exists

### Backend — `backend/app/api/audit.py`
- `GET /api/audit/summary` — total claims, decisions, payments, outcome breakdown, decision-maker activity counts.
- `GET /api/audit/decisions` — every claim status-change event across all claims, newest first. Filterable by status and free-text search in the frontend.
- `GET /api/audit/claims/{id}` — full claim record with calculation inputs, complete history, payment record and the agent run that generated it (if any).
- `GET /api/audit/agent-runs` — all saved agent investigation runs (most recent 20), with full trace and per-farm compliance outcomes.
- `GET /api/audit/payments` — all simulated payment records with reconciliation report.
- All endpoints enforce `insurer | admin | auditor` role via `require_role`.

### Frontend — `frontend/src/features/auditor/AuditConsolePage.tsx`
- Route: `/auditor/audit` (also accessible to insurer and admin).
- Summary stat cards (total claims, decisions, payments, total paid).
- Status breakdown badges + decision-maker activity table.
- **Decisions tab**: searchable, filterable timeline of every status change — actor UID, timestamp, from/to status, reason, claim/event IDs, agent run link.
- **Payments tab**: every simulated payment with destination, reference and inline reconciliation badge.
- **Agent runs tab**: all saved agent runs with agent summaries always visible and an expandable full tool-call/hand-off trace.

### Auditor dashboard updated
- `/auditor` now features the Audit Trail card prominently above the read-only access grid.

### Admin dashboard rebuilt
- `/admin` now shows live platform stats (pulled from `/api/audit/summary` and `/api/claims/stats/summary`), quick links to Audit Trail and Audit Console, the full operations grid, and a decision-activity bar chart by user UID.

## Not done
- Financial export (CSV/PDF download of decisions or payments).
- Per-claim PDF certificate of settlement.
- Cross-period comparison or trend charts.
- Notifications (future scope — see ROADMAP.md).
