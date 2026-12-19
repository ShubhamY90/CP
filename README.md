# ClaimPilot

**Agentic climate insurance intelligence & financial risk platform (B2B2C)**

ClaimPilot combines AI agents, satellite imagery, sensor networks, and a deterministic policy engine to investigate climate events and settle parametric crop-insurance claims transparently. All payments are **simulated** — no real money moves.

---

## Table of contents

1. [What it does](#what-it-does)
2. [How a claim flows](#how-a-claim-flows)
3. [Role overview](#role-overview)
4. [Feature walkthrough](#feature-walkthrough)
   - [Landing & auth](#landing--auth)
   - [Farmer portal](#farmer-portal)
   - [Insurer operations](#insurer-operations)
   - [Command Centre (3D risk map)](#command-centre-3d-risk-map)
   - [Claims & payments](#claims--payments)
   - [Basis Risk Monitor](#basis-risk-monitor)
   - [Real-data replay (RWBCIS)](#real-data-replay-rwbcis)
   - [Auditor console & Audit Trail](#auditor-console)
   - [Admin panel](#admin-panel)
5. [Architecture](#architecture)
6. [Stage completion status](#stage-completion-status)
7. [Run locally](#run-locally)
8. [Key engineering notes](#key-engineering-notes)

---

## What it does

| Capability | Detail |
|---|---|
| Farmer registration | Farmers trace their own farm boundary on a live satellite map; area is auto-calculated from the polygon |
| Policy management | Insurers issue parametric policies with per-farm rainfall trigger and full-payout thresholds |
| Weather simulation | Six scenario presets (Normal Weather, Moderate Rainfall, Severe Flood, Localised Cloudburst, Faulty Rain Gauge, Broad District-Wide Rainfall) drive a moving storm engine and 18 simulated sensors |
| Sensor fault detection | LightGBM classifier distinguishes `normal`, `spike`, `stuck`, `drift`, `dead`, and `genuine_localised_cell` conditions; each sensor gets a trust score |
| Farm-level risk | Gaussian Process / Kriging spatial estimation produces a per-farm rainfall estimate with uncertainty bounds, weighted by sensor trust |
| Four AI agents | Storm Intelligence → Sensor Investigation → Claims Resolution → Compliance & Audit, orchestrated via LangGraph with shared state and human approval checkpoints |
| Deterministic claim engine | Graduated payout formula: `severity = clip((μ − T_start) / (T_full − T_start), 0, 1)` applied to sum insured; LLM only explains the result |
| Basis Risk Monitor | Per-farm indicator layer showing where the rainfall index and actual farm conditions may diverge; never creates or changes a claim |
| Real-data replay | Real IMD district rainfall (Maharashtra, Aug–Nov 2026) paid under RWBCIS excess-rainfall term-sheet rules; engine validated against the scheme's own published worked example |
| Simulated payments | Approve → pay with idempotency key `farm_id + event_id + policy_id`; duplicate payments are blocked at the database level |

---

## How a claim flows

```
Storm event detected
      │
      ▼
Storm Intelligence Agent  ──→  identifies affected farms, estimates exposure
      │
      ▼
Sensor Investigation Agent ──→  classifies sensor readings, computes trust scores,
                                 distinguishes faulty sensors from genuine local rain
      │
      ▼
Claims Resolution Agent  ──→  retrieves policy, runs deterministic engine,
                               proposes PAY / ADVANCE / HOLD / NONE
      │
      ▼
Compliance & Audit Agent ──→  checks limits, duplicates, evidence completeness,
                               pauses for human approval
      │
      ▼
Insurer approves / holds / rejects  ──→  simulated payment dispatched
      │
      ▼
Farmer sees status + settlement explanation
```

![Claim pipeline](docs/img/claim_pipeline.png)

The payout amount is always determined by the formula, never by the LLM:

![Payout curve](docs/img/payout_curve.png)

---

## Role overview

![Landing hero](docs/img/screenshots/01_landing_hero.png)

![Landing features](docs/img/screenshots/01_landing_features.png)

| Role | Access | Key pages |
|---|---|---|
| **Farmer** | Own farms, policies, claims | Dashboard, My Farms, Farm Map, Claims, Bank, Profile |
| **Insurer** | All farms, all policies, full operations | Dashboard, Farmer Registry, Policies, Operations Map, Command Centre, Claims, Basis Risk, Replay |
| **Auditor** | Read-only across all insurer views | Audit Trail (`/auditor/audit`), Claims, Command Centre, Basis Risk, Replay, Farmers, Policies |
| **Admin** | Full platform access | Admin panel (live stats + all routes), Audit Trail, all insurer routes |

---

## Feature walkthrough

### Landing & auth

**Landing page** — hero with a background video, role cards (Farmers / Insurers & Banks / Auditors) and live stats (100+ simulated farms, 4 AI agents, 12 weather gauges, 100% audit trail).

**Sign in** — Firebase Auth with server-side role verification. Demo accounts: `farmer@paratrust.dev`, `insurer@paratrust.dev`, `auditor@paratrust.dev`, `admin@paratrust.dev`.

![Login](docs/img/screenshots/02_login.png)

**Registration** — four-role selector (Farmer, Insurer, Auditor, Admin). Choosing Farmer automatically creates the `users`, `farmer_profiles`, and `farmers` Firestore documents at sign-up.

![Register](docs/img/screenshots/03_register.png)

---

### Farmer portal

![Farmer dashboard](docs/img/screenshots/15_farmer_dashboard.png)

The farmer dashboard shows:
- **Stats row** — active claims, total paid so far, active policies, registered farms and total hectares
- **Notification bell** — in-app updates for every notable claim status change (created, under investigation, approved, paid, rejected, on hold, disputed). Red badge shows unread count (transitions into non-terminal statuses in the last 7 days). Clicking any notification goes directly to that claim. No external service required — derived from claim history.
- **To-do banners** — context-aware nudges (add a farm, add a bank account, check verification status)
- **Active claims** — each with a status tracker bar (Created → Under Investigation → Recommended → Awaiting Approval → Approved → Paid)
- **Apply for a claim** — farmer selects a farm; the insurer then opens it in the Command Centre to assess
- **My Policies** — policy number, trigger/full thresholds, coverage dates
- **Payout account** — masked account number and verification status
- **Quick links** — My Farms, Farm Map, Profile, Bank

#### Farm registration — 3-step boundary trace

Farmers locate their land on a live Esri satellite tile layer, then manually trace the boundary.

**Step 1 — Find your land**: search by village/location or pan the map to the field plots.

![Farm registration step 1](docs/img/screenshots/09_farm_reg_step1.png)

**Step 2 — Trace boundary**: click corners to build the polygon; draggable white-ringed handles for fine adjustment; Undo point and Redraw available; area in hectares computed live from the polygon.

![Farm registration step 2](docs/img/screenshots/09_farm_reg_step2.png)

**Step 3 — Review & save**: summary of farm name, location, crop, boundary points, and total area. A snapshot of the traced map is uploaded to Cloudinary through the backend (the Cloudinary secret never reaches the browser). Self-crossing or implausibly sized polygons are rejected before this step.

![Farm registration step 3](docs/img/screenshots/09_farm_reg_step3.png)

#### My Farms

Saved farms appear as cards with the Cloudinary satellite image, hectare count, crop, season, and an **Edit boundary** button that reloads the saved polygon for adjustment.

![My Farms](docs/img/screenshots/10_my_farms.png)

#### Farm Map

The farmer's own registered boundary highlighted on a full-screen satellite map, centred on their farm. Layer and legend controls visible.

![Farm Map](docs/img/screenshots/12_farm_map.png)

#### My Claims

Every claim on the farmer's policies with the exact amount and the reason it was calculated that way. If no policy trigger has been crossed the page shows the empty state.

![Farmer claims](docs/img/screenshots/11_farmer_claims_empty.png)

#### Bank account

Farmers register their payout account (holder name, account number, bank name, IFSC). Only the last 4 digits are stored; the full number is never shown again after submission.

![Bank account](docs/img/screenshots/13_bank_account.png)

#### Profile

Name, phone, address, district, and state. Saved to Firestore.

![Farmer profile](docs/img/screenshots/14_farmer_profile.png)

---

### Insurer operations

![Insurer dashboard](docs/img/screenshots/04_insurer_dashboard.png)

Six operation cards: **Farmer Registry**, **Policy Management**, **Operations Map**, **Command Centre (3D)**, **Claims & Payments**, **Replay**.

#### Farmer Registry

Searchable table of every registered farmer — name, email, district, farm count, policy count. Click any row to open the farmer detail page with their farm image, boundary, and linked policy.

![Farmer registry](docs/img/screenshots/05_farmer_registry.png)

#### Policy Management

Full policy list with stat cards (total, active, needing attention, active sum insured), tabs for Active / Expired / Cancelled, and a per-row search. Each row shows policy number, farmer, farm, coverage dates, rain trigger → full thresholds, sum insured, status, and Map / Edit actions.

![Policy list](docs/img/screenshots/06_policy_list.png)

---

### Command Centre (3D risk map)

The Command Centre is the core operational tool. It runs every farm through the full pipeline — simulated sensors → LightGBM fault detection → Gaussian Process spatial estimation → deterministic claim engine — on every control change, typically in under 100 ms.

#### 2D view — Normal Weather

Farm polygons rendered on the satellite image at their traced GPS coordinates. Sensor markers (cyan dots) distributed across the land. Summary panel on the right shows occupied land, affected farms, eligible claims, and total liability.

![Command Centre 2D normal](docs/img/screenshots/08_command_2d_normal.png)

#### 3D view — Severe Flood

Extruded farm polygons coloured by risk (green → amber → orange → red). The height of each extrusion reflects estimated rainfall. All farms red under the Severe Flood preset.

![Command Centre 3D severe](docs/img/screenshots/08_command_3d_severe.png)

#### 3D view — Localised Cloudburst

A localised storm placed over part of the land. Farms directly under the storm cell are red/orange; farms outside it remain green, demonstrating the spatial estimation correctly isolating the event.

![Command Centre 3D localised](docs/img/screenshots/08_command_3d_localised.png)

#### 3D view — Broad District-Wide Rainfall

All farms at high risk (orange/amber) under a district-wide moderate event. Controls panel shows the district rain slider set to 36 mm/hr with no localised storm.

![Command Centre 3D broad](docs/img/screenshots/08_command_3d_broad.png)

#### 3D view — Moderate Rainfall

Farms at moderate risk (yellow/amber), showing the graduated colour scale between low and severe.

![Command Centre 3D moderate](docs/img/screenshots/08_command_3d_moderate.png)

#### 3D view — Faulty Rain Gauge

Two sensors (RG-03 spike, RG-09 dead) injected as faulty. The affected sensors turn red on the map; one farm near the faulty sensor shifts to orange while the rest remain at lower risk — the trust-weighted GP estimate correctly down-weights the faulty readings rather than trusting them blindly.

![Command Centre 3D faulty](docs/img/screenshots/08_command_3d_faulty.png)

#### Controls panel

Right sidebar contains:
- **Scenario presets** — Normal Weather, Moderate Rainfall, Severe Flood, Localised Cloudburst, Faulty Rain Gauge, Broad District-Wide Rainfall
- **Rainfall sliders** — district-wide intensity (mm/hr), localised storm intensity and radius
- **Place storm on map** — click to position the storm cell
- **Sensors** — total sensor count slider, fault injection (spike / stuck / drift / dead) targeting specific gauges
- **Storm timeline** — Play / Reset, life-cycle progress slider (build-up → peak → fade)

#### Agent investigation panel

**🤖 Run agent investigation** button in the top header bar (insurer and admin only). Clicking it runs all four LangGraph agents against the current slider state and opens a slide-over panel showing:

- Per-agent summaries (LLM-generated if a key is configured, deterministic template text otherwise) and any concerns raised
- Per-farm compliance outcome — ready for approval / needs investigation / blocked / no action — with the engine's explanation
- Full tool-call and hand-off trace (expandable), including timing for each step
- LLM status badge — which model was used, or "templated text" if no key is set
- **Send N claim(s) to review queue** button — creates claims in AWAITING_APPROVAL / UNDER_INVESTIGATION status and navigates to `/insurer/claims` automatically. Nothing is approved or paid until a person acts there.

![Command Centre agent investigation](docs/img/screenshots/08_command_agent.png)

---

### Claims & payments

![Claims top](docs/img/screenshots/07_claims_top.png)

**Stat cards**: Awaiting approval (with ₹ exposure), Under investigation, Challenged by farmer, Approved unpaid (with ₹), Paid simulated (with ₹), Approved exposure total.

**New claim calculation panel**: select policy, enter event ID, rainfall mm, uncertainty ±mm, sensor trust 0–1. Preview runs the engine without creating a record; Create submits it. Duplicate farm+event+policy combinations are blocked.

**Claim cards**: each shows recommended amount, outcome (PAY / HOLD / NONE), rainfall vs trigger, sensor trust, and status badge. Expanding "Show reasons & history" reveals the per-step audit trail.

![Claims cards](docs/img/screenshots/07_claims_cards.png)

**Approval workflow**: AWAITING_APPROVAL → Approve / Hold / Reject (reason required). APPROVED → **Send simulated payment** button dispatches a transaction with a reference number and marks the claim PAID. The idempotency key `farm_id + event_id + policy_id` prevents duplicate payments.

**Dispute workflow**: farmers can challenge a decision. The insurer sees the dispute reason in the claim card, types a response, and either upholds (queues a supplementary claim) or dismisses.

**Payments reconcile** badge confirms all approved amounts equal the sum of PAID transactions.

---

### Basis Risk Monitor

`/insurer/basis-risk` — where the rainfall index and what farmers actually experience may diverge.

**Scatter plot** — payout % of sum insured (y-axis) vs reported crop loss % or modelled damage proxy (x-axis). Dots below the diagonal = possible under-compensation; above = possible over-compensation. Hollow dots have no loss report (model proxy only); solid dots are report-backed.

**Farm table** — per-farm verdict badges: `aligned` (green), `under_risk` (amber), `over_risk` (purple), `mixed` (pink), `no_cover` (red), `uninsured` (grey). Sortable by priority, rain vs trigger, sum insured, or payout–loss gap.

**Detail panel** — clicking any farm row opens the payout curve chart (shows exactly where the farm's estimated rainfall sits on the trigger → full → cap curve), individual flag cards, and a form to record a field observation.

> All indicators are for human review only. A flag never creates, changes, or cancels a claim.

---

### Real-data replay (RWBCIS)

`/insurer/replay` — real IMD district rainfall for Maharashtra (19 Aug – 14 Nov 2026) replayed under India's Restructured Weather Based Crop Insurance Scheme excess-rainfall rules.

**Engine validation**: the tool first shows our engine's output against the scheme's own published worked example — every case must match before proceeding.

**Term sheet**: three phases with Strike 1, Strike 2, Exit thresholds and ₹/mm/ha notionals displayed inline.

**District table**: all evaluated districts with their peak 2-day rainfall (the scheme's index), payout, and flags for NEAR_MISS and HEAVY_WEEK_LOW_PAYOUT basis-risk events.

**District detail panel**: SVG rainfall chart with rolling 2-day rainfall line, phase bands, and dashed Strike/Exit lines. Phase-by-phase calculation shown step by step. Basis risk callout shows near-misses, peak 7-day rainfall, and what the payout would have been under a 1-day or 3-day index window instead of 2-day.

---

### Auditor console

`/auditor` — landing hub with a prominent link to the Audit Trail and read-only access to all insurer views.

#### Audit Trail — `/auditor/audit`

![Audit trail](docs/img/screenshots/16_audit_trail.png)

**Summary cards** — total claims, decisions, payments, total paid (simulated). Status breakdown badges and decision-maker activity table show which user UIDs have taken how many actions.

**Decisions tab** — every claim status-change event across the whole platform, newest first. Searchable by claim ID, farm ID, event ID, actor or reason text. Filterable by transition status (AWAITING_APPROVAL → APPROVED → PAID etc.). Each row shows: actor UID, timestamp, from → to status, amount, claim/event IDs, and an expandable reason field. Agent run ID is shown when the claim originated from an investigation. **⬇ Export CSV** button downloads the full audit log for offline analysis.

![Audit CSV export button](docs/img/screenshots/18_audit_csv_export.png)

**Payments tab** — every simulated payment record with destination (masked account, bank name, holder), transaction reference (real Razorpay order ID when `razorpay_test` mode is configured, or `SIM-` reference otherwise), and an inline reconciliation badge confirming that the sum of PAID claims equals the sum of payment records. **⬇ Export CSV** button downloads the complete payment ledger with Razorpay order IDs, destination details, and engine versions.

**Agent runs tab** — all saved agent investigations (most recent 20). Each shows the event ID, approval status, LLM badge, elapsed time, all four agent summaries, and an expandable full tool-call/hand-off trace.

---

### Admin panel

`/admin` — full platform access with live stats.

**Platform snapshot** — total claims, decisions, payments and simulated total paid, pulled live on load. Second row shows awaiting approval, under investigation, approved unpaid and disputed counts.

**Decision activity** — bar chart of action counts by user UID across the platform.

**Quick access** — direct links to the Audit Trail and Audit Console.

**Operations grid** — the full insurer operations dashboard: Farmer Registry, Policy Management, Command Centre, Claims & Payments, Basis Risk, Replay.

![Admin dashboard](docs/img/screenshots/17_admin_dashboard.png)

---

## Architecture

```
backend/    FastAPI · Firebase Auth + Firestore · Cloudinary
  app/api         auth, farmers, policies, geo, sensors, simulation,
                  risk, claims, claim_requests, command, agents,
                  basis_risk, backtest, premium, my_claims, audit
  app/core        config, Firebase auth, role guards
  app/services    firestore, cloudinary, geo, simulation,
                  fault_detection (LightGBM), risk (GP/Kriging),
                  era5_loader, command_centre, claims, basis_risk,
                  sensor_forensics, disputes, payments,
                  rwbcis_backtest, agents/

frontend/   React 18 · TypeScript · Vite · MapLibre GL JS · Tailwind CSS
  src/features    landing, auth, farmer, insurer, auditor (dashboard + audit trail), admin,
                  map, simulation, sensors, risk
  src/api         typed fetch wrappers for every backend route
  src/i18n        English, Hindi (hi), Marathi (mr)
```

**Key technology choices**

| Concern | Choice | Reason |
|---|---|---|
| Map rendering | MapLibre GL JS | Open-source, supports 3D terrain, custom GeoJSON layers, raster tile overlay |
| Spatial estimation | Gaussian Process / Kriging | Produces uncertainty bounds, not just point estimates |
| Sensor classification | LightGBM | Fast, interpretable feature contributions for the forensics panel |
| Agent orchestration | LangGraph | Explicit state machine; each node is a named agent with typed inputs/outputs |
| Auth | Firebase Auth | Per-role custom claims; token validated server-side on every request |
| Image storage | Cloudinary | Farm boundary snapshots uploaded via backend; secret never touches the browser |
| Payments | Razorpay (test mode) + simulation | Real Razorpay orders created for every settlement (verifiable in dashboard), actual disbursement simulated. Idempotency key enforced at DB level |
| Audit export | CSV streaming | Full decision log and payment ledger downloadable for compliance filing |
| Notifications | In-app only | Derived from claim history; no external provider. Future: SMS/WhatsApp via Twilio/MSG91 |

---

## Stage completion status

| Stage | Name | Status |
|---|---|---|
| 1 | Website foundation & user login | ✅ Complete |
| 2 | Farmer & policy management | ✅ Complete |
| 3 | Satellite map & geographic monitoring | ✅ Complete |
| 4 | Weather & flood simulation | ✅ Complete |
| 5 | Sensor fault detection & trust scoring (LightGBM) | ✅ Complete |
| 6 | Farm-level risk assessment (GP/Kriging, ERA5) | ✅ Complete |
| 7 | Four AI agents (LangGraph) | ✅ Built — Command Centre → "Run agent investigation", `backend/app/services/agents` |
| 8 | Claim calculation — deterministic engine + approvals | ✅ Backend complete |
| 9 | Insurer claims review & simulated payments | ✅ Built — `/insurer/claims` |
| 10–12 | Farmer tracking, audit, integration & demo | 🟡 Farmer claim views and disputes built; demo polish pending |
| 11 | Audit console | ✅ Built — `/auditor/audit` (decision timeline, payments, agent runs) |
| 13 | Farm-level 3D monitoring & rainfall simulation | 🟡 First version built — `/insurer/command` |
| 14 | Basis risk monitor & sensor forensics | 🟡 Built — `/insurer/basis-risk`, Command Centre sensor panel |

---

## Run locally

Credentials and first-time setup: see [SETUP.md](SETUP.md).  
`backend/.env` (gitignored) must hold the Firebase service-account values and `CLOUDINARY_URL`.

**Backend** (from `backend/`):
```bash
python3 -m venv .venv && source .venv/bin/activate   # Windows: .venv\Scripts\activate
pip install -r requirements.txt
uvicorn app.main:app --reload --reload-dir app --port 8000
```

**Frontend** (from `frontend/`):
```bash
npm install
npm run dev
```

| URL | Purpose |
|---|---|
| `http://localhost:5173` | Landing page |
| `http://localhost:5173/login` | Sign in |
| `http://localhost:5173/register` | Farmer registration |
| `http://localhost:8000/docs` | FastAPI interactive docs |

**Demo accounts** (provisioned on first login):

| Email | Role |
|---|---|
| `farmer@paratrust.dev` | Farmer |
| `insurer@paratrust.dev` | Insurer |
| `auditor@paratrust.dev` | Auditor |
| `admin@paratrust.dev` | Admin |

---

## Key engineering notes

- **Firestore hang on some macOS/Python 3.14 setups**: gRPC's default DNS resolver can fail. `app/__init__.py` sets `GRPC_DNS_RESOLVER=native` before gRPC loads.
- **`--reload-dir app`** on the uvicorn command matters — without it, installing packages into the venv triggers reload storms.
- **Firestore rules are fully open** (development only) — lock them down before any real deployment.
- **Farm registration never auto-detects or verifies ownership** — the farmer manually traces the boundary; the system records it as-is.
- **The LLM only explains** — every payout amount comes from the deterministic engine. Agent explanations are written by Gemini (`gemini-flash-lite-latest` via Google's OpenAI-compatible endpoint). If `LLM_API_KEY` is not configured, explanations fall back to deterministic template text — the pipeline and all four agents still run; only the natural-language summaries differ.
- **Duplicate payment prevention** — idempotency key `farm_id + event_id + policy_id` enforced at database level; replaying the same event never creates a second payment.
- **Razorpay integration** — Every simulated payment creates a real Razorpay order (test mode) with a verifiable `order_id` stored in the payment record and visible in the Razorpay dashboard. If Razorpay is unreachable, falls back to `SIM-` reference silently. Actual disbursement (Razorpay Payouts API) requires Razorpay X business verification.
- **Audit export** — CSV download buttons on the Decisions and Payments tabs generate timestamped files (`audit_log_YYYYMMDD_HHMMSS.csv`, `payment_ledger_YYYYMMDD_HHMMSS.csv`) with full audit trail and payment details including Razorpay order IDs, destination accounts, and engine versions.
- **In-app notifications (farmer)** — Bell icon in navbar (farmers only) shows unread count (red badge). Notifications derived from claim history: every status transition (created, approved, paid, rejected, etc.) becomes a notification with icon, title, and detail. Clicking any notification navigates to that claim. Auto-refreshes every 60 seconds. No external service or database table required — read-only view of existing claim data.
- **LightGBM model trains on startup** — the sensor-fault classifier is trained from synthetic data once per process start (seeded, deterministic) and cached. First request after a cold start may be ~1–2 s slower.

## Future scope

- **SMS/WhatsApp/email notifications** — the in-app notification system is built and working. Extending it to SMS/WhatsApp/email requires a provider integration (Twilio, MSG91, etc.). The data hooks exist in the claims and disputes services.
- **Satellite evidence** — wiring real satellite imagery into Agent 2 (Sensor Investigation) for independent corroboration of sensor readings.
- **Photo evidence on disputes** — farmers attaching images to a challenge.
- **Real payment disbursement** — Razorpay Payouts API (requires Razorpay X business account). Current implementation creates real Razorpay orders for audit trail; actual money transfer is simulated.

---

Full plan: [docs/ROADMAP.md](docs/ROADMAP.md) · Stage notes: [docs/stages/](docs/stages/)
