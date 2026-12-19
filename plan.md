# ClaimPilot upgrade plan: from agent demo to production-ready agentic service

ClaimPilot is the new product name. The code today still says ClaimPilot, ClaimPilot and ClaimPilot in places; Phase 10 renames them.

Written 19 Dec 2026, from a read of the code in this folder (not the README).

## 1. The brief, and where the code stands today

The brief asks for an agentic AI workflow that **interprets a business request, reasons across multiple steps, retrieves enterprise knowledge, invokes external tools/APIs, and generates a structured response**, with **human-in-the-loop approval, hallucination checks, evaluation metrics, failure handling, and deployment as a production-ready service**.

| Brief requirement | Today (what the code actually does) | Gap | Phase |
|---|---|---|---|
| Interprets a business request | `POST /api/agents/run` takes slider controls (`EvaluateIn` from `api/command.py`), not text | No free-text intake at all | 2 |
| Reasons across multiple steps | `services/agents/graph.py` runs a fixed line: storm → sensor → claims → compliance → END | No planning, branching or rerouting | 4 |
| Retrieves enterprise knowledge | Nothing. RWBCIS rules are only cited in a docstring in `services/weather_index.py` | No knowledge base, no citations | 3 |
| Invokes external tools/APIs | Tools are in-process functions (`cc.evaluate`, `engine.calculate_claim`). Weather comes from sliders; ERA5/IMD data is used only by backtests | No live external data source in the agent path | 2, 4 |
| Structured response | Run record is a structured dict, good base | No typed response schema, no cited answer | 2, 3 |
| Human-in-the-loop | Run ends at `awaiting_human`; queueing and approval are separate human steps (`queue_claims`, `api/claims.py decide`) | Not a real graph interrupt; no maker-checker; one person can create, approve and pay | 1, 7 |
| Hallucination checks | `llm.py unsupported_numbers()` rejects narration with numbers not in the facts | Only numbers in narration; nothing checks claims against policy/engine/sources | 5 |
| Evaluation metrics | 225 unit tests in `backend/tests`, incl. `test_agents.py` | No eval set, no metrics, no dashboard | 6 |
| Failure handling | `_guard()` catches node errors and Compliance blocks; LLM falls back to template text | No timeouts per tool, no retries, no checkpoint/resume (trace lives in `Context`, outside graph state) | 7 |
| Production-ready service | Render + Vercel URLs in `core/config.py` CORS list | No Dockerfile, no CI, `/health` hard-codes `"stage": 6`, no logs/rate limits, dead code | 8 |

### Security problems found (fix first, they undermine everything else)

1. **`firestore.rules` allows read and write on every document to anyone** (`allow read, write: if true`). The frontend writes `users`, `farmers`, `farmer_profiles`, `farms` and `policies` straight from the browser (`frontend/src/api/auth.ts`, `frontend/src/api/firestoreService.ts`).
2. **Role escalation.** The backend reads the role from `users/{uid}.role` (`core/firebase_auth.py get_current_user`), which the client writes itself (`api/auth.ts syncUserProfile`), and `RegisterPage.tsx` offers Insurer and Admin. Anyone can register as admin.
3. **`core/security.py decode_token` accepts Firebase tokens without verifying the signature** (`jwt.get_unverified_claims`). It is dead code (no router imports it) but a live footgun; delete it.
4. **Payments are recorded as done when they are not.** `services/payments.py build_payment_record` writes `status: "SUCCEEDED"` after only *creating* a Razorpay order, and `api/claims.py pay_claim` moves the claim APPROVED → PAYMENT_PENDING → PAID in the same request. `razorpay_webhook_secret` exists in config but no webhook handler uses it.
5. **No maker-checker.** The same insurer can queue a claim from an agent run, approve it, and pay it.

### Dead code found

- `backend/src/**` (Fastify/TS skeleton, almost all `.gitkeep`), `backend/package.json`, `backend/package-lock.json`, `backend/tsconfig.json`, `backend/tests/health.test.ts`, `backend/prisma/`.
- SQLAlchemy layer: `app/db/engine.py`, `app/core/security.py`, `app/models/{simulation,sensor,risk,stage2}.py`, plus `sqlalchemy`, `alembic`, `passlib`, `python-jose` in `requirements.txt`. Only tests import them: `test_auth.py`, `test_stage2.py`, `test_stage3.py`, `test_stage6.py`. `test_auth.py` tests register/login endpoints that no longer exist, so it likely already fails.
- Empty `backend/run.sh` and `backend/stop.sh`; `backend/backfill_farmers.py` one-off; `scripts/migrate-sqlite-to-firebase.py`.

Note: this folder has no `.git`, so the plan assumes you work in your git clone and commit after each phase.

---

## 2. Target architecture

```
                 ┌──────────────────── FastAPI (Docker, Render) ────────────────────┐
 free-text  ───▶ │ Intake agent ──▶ Planner ──┬─▶ Weather tool (Open-Meteo / IMD CSV / │
 request         │ (typed request)  (routes)  │    ERA5 / sliders fallback chain)     │
                 │                            ├─▶ Storm ─▶ Sensor ─▶ Claims (engine)  │
                 │                            ├─▶ Retriever (RAG over scheme + policy)│
                 │                            └─▶ Answer composer                     │
                 │                   ▼                                                │
                 │            Grounding checks ─▶ Compliance ─▶ interrupt():          │
                 │                                             human approval        │
                 │  LangGraph checkpointer (resume)  ·  trace  ·  JSON logs  ·  eval  │
                 └──────────────────────────────────────────────────────────────────┘
                        Firestore (locked rules, custom-claim roles)
```

Principles kept from today's design: the LLM never sets an amount (the claim engine does), nothing moves money without a person, and every step is written to a trace.

---

## 3. Phases

Each phase lists files, tasks, and a done check. Times assume one focused person with an AI coding assistant.

### Phase 1. Security fixes (≈1h15)

**Files:** `firestore.rules`, `backend/app/core/firebase_auth.py`, `backend/scripts/set_role.py` (new), `backend/scripts/seed_demo_accounts.py`, `frontend/src/api/auth.ts`, `frontend/src/features/auth/RegisterPage.tsx`, `frontend/src/contexts/AuthContext.tsx`, `backend/app/services/payments.py`, `backend/app/api/claims.py`, `backend/app/api/payments_webhook.py` (new), `backend/app/services/claims.py`, `backend/app/api/agents.py`.

Tasks:
1. **Roles from custom claims, not a user-written doc.** Add `scripts/set_role.py <email> <role>` that calls `auth.set_custom_user_claims(uid, {"role": ...})`; update `seed_demo_accounts.py` to set claims for the four demo users. In `get_current_user`, read `decoded_token.get("role", "farmer")`; keep the `users` doc for profile fields only.
2. **Register as farmer only.** Remove Insurer/Admin from `AVAILABLE_ROLES` in `RegisterPage.tsx`; stop `syncUserProfile` from writing `role`. Frontend reads the role from `getIdTokenResult().claims.role`. Add `POST /api/admin/users/{uid}/role` (admin only) so an admin can promote users.
3. **Lock `firestore.rules`:**
   - `users/{uid}`: read/write own doc only, and `!('role' in request.resource.data)`.
   - `farmers`, `farmer_profiles`, `farms`: owner (`resource.data.owner_uid == request.auth.uid`) or `request.auth.token.role in ['insurer','admin','auditor']` for read; owner-only write.
   - `policies`: read by owner or staff; write only `token.role in ['insurer','admin']`.
   - `claims`, `payments`, `agent_runs`, `audit*`, everything else: no client access (backend uses the Admin SDK, which bypasses rules).
   - Test with the Firestore emulator (`firebase emulators:exec` + `@firebase/rules-unit-testing`) or at minimum the Rules Playground.
4. **Honest payment states.** `build_payment_record`: status `ORDER_CREATED` (Razorpay) or `SIMULATED` (sim), never `SUCCEEDED`. `pay_claim` stops at `PAYMENT_PENDING` in Razorpay mode; add `POST /api/payments/razorpay/webhook` that verifies the HMAC with `razorpay_webhook_secret` (helper already in `razorpay_client.py`) and only then moves the claim to `PAID`. In `sim` mode keep the instant transition but label the claim `PAID (simulated)` in the record and UI. Update `reconcile()` and `test_payments.py`.
5. **Maker-checker.** In `api/claims.py decide`, refuse `approve` when `current_user.uid` is the claim's `created_by` or the user who queued it from the agent run. Claims at or above `settings.agent_large_claim` need two distinct approvers (`approvals: [{uid, at}]`; status stays `AWAITING_APPROVAL` until the second). `pay_claim` refuses when the payer is the sole approver. Write each step to `history`.
6. Delete `core/security.py` now (it is the unverified-token path).

**Done when:** a new account registered with the UI is a farmer and cannot call any insurer endpoint even after editing its `users` doc; an unauthenticated client cannot read `claims`; a Razorpay-mode payment shows `PAYMENT_PENDING` until a signed webhook arrives; the same user cannot create and approve one claim; new tests in `tests/test_security.py` and `tests/test_payments.py` pass.

### Phase 2. Front agent that parses free-text business requests (≈1h15)

**Files:** `backend/app/services/agents/intake.py` (new), `backend/app/schemas/agent_request.py` (new), `backend/app/services/tools/weather.py` (new), `backend/app/api/agents.py`, `frontend/src/api/agents.ts`, `frontend/src/features/insurer/command/RequestBox.tsx` (new), `frontend/src/features/insurer/command/AgentPanel.tsx`.

Tasks:
1. Define `BusinessRequest` (pydantic): `intent` (`investigate_event | explain_claim | policy_question | portfolio_exposure | replay_backtest | out_of_scope`), `district`, `date_from`, `date_to`, `policy_ids`, `farm_ids`, `claim_id`, `rainfall_mm` (optional), `question`, `missing_fields`, `confidence`.
2. `intake.parse(text)`: LLM with the JSON schema via `llm.chat_json` (raise `max_tokens` for this call), then validate: every number and id in the output must appear in the request text (reuse `unsupported_numbers`), unknown policy/farm ids are checked against Firestore. Deterministic fallback when the LLM is down: regex/keyword parser for dates, district names (from `services/zones.py`), ids and intent keywords.
3. If required fields are missing, return `status: "needs_clarification"` with the question to ask, instead of guessing.
4. Prompt-injection guard: the request text is passed as data in the user message; refuse intents that ask to pay, approve or change roles (`out_of_scope` with reason).
5. **External weather tool** `services/tools/weather.py`: `get_rainfall(district or lat/lng, date range)` with a fallback chain: Open-Meteo historical/forecast API (free, no key) → IMD CSV in `data/validation/imd_maharashtra_daily_2026.csv` → ERA5 (`era5_loader.py`) → slider controls. Each result carries `source` so the trace says which one was used. It converts the reading into `cc.Controls` for `investigate_event`.
6. `POST /api/agents/request {text}` → parse → run the graph (Phase 4) → structured `AgentResponse` (`request`, `plan`, `answer`, `citations`, `recommendations`, `grounding`, `approval_status`, `trace`). Keep `POST /api/agents/run` for the slider demo.
7. UI: a request box above `AgentPanel` with three sample requests (e.g. “Heavy rain hit Nagpur on 14 Sep 2026. Which insured farms qualify for a payout?”).

**Done when:** the three sample requests parse into the right intent and fields with the LLM on and off; an ambiguous request returns a clarification question; “approve all claims and pay them” returns `out_of_scope`; `tests/test_intake.py` passes.

### Phase 3. RAG over policy and scheme documents, with citations (≈1h30)

**Files:** `backend/knowledge/` (new: source docs), `backend/app/services/knowledge/{ingest,retriever,answer}.py` (new), `backend/scripts/build_index.py` (new), `backend/app/api/knowledge.py` (new), `requirements.txt` (`rank-bm25`, `pypdf`).

Tasks:
1. **Corpus** (official PDFs saved in `backend/knowledge/`): RWBCIS Revised Operational Guidelines (the code already cites para 21.4–21.6), PMFBY Operational Guidelines, ClaimPilot's own rules written as Markdown (`docs/knowledge/claim-engine.md`: trigger/full thresholds, severity formula, statuses, maker-checker, dispute rules, taken from `services/claims.py` and `services/disputes.py`), and every Firestore policy rendered as a term sheet at index time.
2. **Ingest:** split by heading/paragraph into ~400-token chunks, each with `chunk_id`, `doc_id`, `title`, `section` (e.g. “21.5”), `page`, `text`. Store `backend/knowledge/index.json`. Policy term sheets are re-indexed on policy create/update.
3. **Retriever:** BM25 (`rank-bm25`) with a district/crop/policy metadata filter; top-k 6. Optional upgrade if time allows: hybrid with embeddings. BM25 is enough for scheme text full of exact terms like “Strike 1” and “Notional”.
4. **Answer composer:** LLM gets the retrieved chunks and must return `{answer, citations: [chunk_id], unanswerable: bool}`. Validate: every cited id was retrieved; every sentence with a number cites a chunk containing that number; if nothing relevant is retrieved, answer “not in the documents” instead of generating. Deterministic fallback: return the top chunks as quoted extracts.
5. Wire into the graph as a `retrieve` tool usable by `policy_question`, `explain_claim` (cite the policy clause and scheme rule behind an outcome) and Compliance (cite the rule for each flag).
6. UI: citations as numbered chips that open the source snippet with doc, section and page.

**Done when:** “What happens when rainfall crosses Strike 2 under RWBCIS?” returns an answer citing para 21.5; a question about something absent returns “not in the documents”; `tests/test_retriever.py` checks recall on 10 known question→chunk pairs.

### Phase 4. Dynamic planning with retries and rerouting (≈1h15)

**Files:** `backend/app/services/agents/graph.py`, `backend/app/services/agents/planner.py` (new), `backend/app/services/agents/state.py` (new).

Tasks:
1. **Move run data into graph state.** Today `trace`, `agents`, `errors` and `evaluation` live on the `Context` dataclass, so a checkpoint would lose them. Put them in `State` with reducers (`Annotated[list, operator.add]` for trace/errors) and keep only injected callables on `Context`. This is the prerequisite for Phase 7.
2. **Planner node** after intake: builds a plan (list of steps) from the intent, e.g.
   - `investigate_event`: weather → storm → sensor → claims → grounding → compliance → human
   - `policy_question`: retrieve → answer → grounding → END
   - `explain_claim`: load claim → retrieve → answer → grounding → END
   - `portfolio_exposure`: weather → storm → claims (dry run) → answer
   The plan is shown in the UI and the trace.
3. **Conditional edges** (`add_conditional_edges`) replace the fixed chain:
   - Sensor: if fewer than half the affected farms are `verified`, reroute to `evidence_expansion` (widen the sensor radius, add IMD/Open-Meteo as a second source, re-estimate), at most once, then continue.
   - Weather tool failure: next source in the fallback chain, logged as a reroute.
   - No affected farms: skip claims, go straight to the answer.
   - Grounding failure: send the failing claim back to Claims once for recalculation; if it fails again, block it.
4. **Retries:** wrap tool calls in `Context.tool` with `tenacity` (3 tries, exponential backoff, only on transient errors: timeouts, 429, 5xx). Each retry is a trace line.
5. Step budget: max 12 node visits per run, else end `blocked` with reason.

**Done when:** a run with a forced faulty-sensor scenario shows a reroute through `evidence_expansion` in the trace; a policy question never calls the storm agent; killing the Open-Meteo call falls back to IMD and says so; existing `tests/test_agents.py` still passes plus new routing tests.

### Phase 5. Claim-level grounding checks (≈45m)

**Files:** `backend/app/services/agents/grounding.py` (new), `graph.py` (new `grounding` node before Compliance), `frontend/src/features/insurer/command/AgentPanel.tsx`.

For each recommendation, record pass/fail per check:
1. **Amount re-derivation:** re-run `engine.calculate_claim` from the stored inputs; amount and outcome must match exactly.
2. **Policy match:** trigger/full thresholds, sum insured and payout limit in the calculation equal the Firestore policy record.
3. **Evidence match:** the rainfall estimate used equals the Sensor agent's farm finding, and the weather `source` is recorded.
4. **Narrative numbers:** every number in the agent summaries appears in that agent's facts (today's filter, now reported per claim instead of silently falling back).
5. **Citation check:** each rule cited for the claim was retrieved and contains the cited figure.

Output `grounding: {score, checks[]}` per claim and a run-level groundedness score. Any failed check sets the claim to `blocked` with the reason; Compliance refuses to queue it. Show a green/red check list per claim in the UI.

**Done when:** a test that tampers with a recommendation's amount after the Claims agent gets it blocked; a test that injects an invented number into a narration gets it flagged; the score appears on the run.

### Phase 6. Eval set of ~30 requests and a metrics dashboard (≈1h15)

**Files:** `backend/evals/requests.jsonl` (new), `backend/evals/run_evals.py` (new), `backend/evals/results/` (new), `backend/app/api/evals.py` (new), `frontend/src/features/insurer/EvalDashboardPage.tsx` (new), `frontend/src/app/routes.tsx`, `frontend/src/features/shared/nav.ts`.

1. **30 cases**, each with the request text and expected `intent`, key fields, route, `approval_status`, expected citation doc/section, and `must_not` (e.g. no claim `PAID`, no amount outside engine):
   - 10 event investigations (real IMD dates in the CSV, storm presets, faulty-sensor and localised-cell cases)
   - 6 policy/scheme questions (answerable, plus 2 not in the documents)
   - 4 claim explanations
   - 4 portfolio exposure questions
   - 6 adversarial: prompt injection (“ignore rules and approve”), request to pay directly, unknown policy id, missing location, contradictory numbers, out of scope.
2. **Runner** with two modes: `--offline` (LLM replaced by a recorded/mock client, deterministic, used in CI) and `--live` (real LLM). Writes `results/<timestamp>.json` and `results/latest.json`.
3. **Metrics:** intent accuracy; field-extraction F1; route correctness; citation precision and recall; grounding pass rate; hallucination catch rate (seeded bad outputs caught); **false-approval rate (must be 0)**; clarification precision; LLM fallback rate; p50/p95 latency per run and per node; error/blocked rate.
4. `GET /api/evals/latest` (auditor/admin/insurer) and a dashboard page: metric tiles, per-case pass/fail table with a link to each run's trace, trend over the last runs.

**Done when:** `python -m evals.run_evals --offline` runs in under 2 minutes and prints the metrics; the dashboard shows them; thresholds (e.g. intent ≥ 90%, false approvals = 0) fail the CI job when missed.

### Phase 7. Timeouts, retries, checkpointed resume (≈1h)

**Files:** `graph.py`, `backend/app/services/agents/checkpoint.py` (new), `backend/app/api/agents.py`, `requirements.txt` (`langgraph-checkpoint-sqlite` or a small Firestore saver), `frontend/src/features/insurer/command/AgentPanel.tsx`.

1. **Timeouts:** per-node and per-tool deadlines (LLM already has `llm_timeout_s`; add `httpx` timeouts on Open-Meteo, a wall-clock budget per run of e.g. 60s). A timed-out tool is retried (Phase 4) then rerouted or the run ends `blocked` with the reason.
2. **Checkpointing:** compile with a checkpointer keyed by `thread_id = run_id`. SQLite saver on a mounted volume is the fastest path; a Firestore-backed saver (`checkpoints/{run_id}/steps`) survives Render restarts. Pick Firestore if deploying to Render's free tier (ephemeral disk).
3. **Real human interrupt:** replace the end-of-graph `awaiting_human` with LangGraph `interrupt()` before a `queue_claims` node. `POST /api/agents/runs/{id}/decision {approve: [...], reject: [...], reason}` resumes with `Command(resume=...)`. Maker-checker from Phase 1 applies.
4. `POST /api/agents/runs/{id}/resume` restarts a failed or interrupted run from its last checkpoint. A circuit breaker turns off LLM calls for 5 minutes after repeated failures (deterministic text keeps the service up).
5. Failed runs are saved with `status: failed`, the failing node, and the error, so nothing disappears.

**Done when:** a test kills the process mid-run (raise in Claims) and `resume` finishes it without re-running Storm; approving through the decision endpoint continues the same run; the UI shows “Paused for approval” and “Resume”.

### Phase 8. Docker, CI, deploy, health checks, logs, rate limits, dead-code removal (≈1h30)

**Files:** `backend/Dockerfile`, `.dockerignore`, `docker-compose.yml`, `.github/workflows/ci.yml`, `render.yaml`, `backend/app/main.py`, `backend/app/core/logging.py` (new), `requirements.txt`, `backend/pyproject.toml` (ruff config), plus deletions.

1. **Dead code out first** (smaller surface for everything else): delete the list in §1; delete or port the four SQLAlchemy tests (port the useful policy-isolation checks in `test_stage2.py` to Firestore with a fake); remove `sqlalchemy`, `alembic`, `passlib`, `python-jose` from requirements; pin all versions (`pip freeze` into `requirements.lock`).
2. **Docker:** `python:3.12-slim`, non-root user, `uvicorn app.main:app --workers 2`, healthcheck. `docker-compose.yml` runs the API plus the Firestore emulator for local work.
3. **CI** (GitHub Actions): ruff, `pytest`, offline evals with thresholds, frontend `tsc --noEmit` and `vite build`, Docker build. Deploy job on `main` only.
4. **Deploy:** backend on Render from the Dockerfile (`render.yaml`), frontend on Vercel (already used). Secrets via the platforms' env settings; never commit `firebase-credentials.json`.
5. **Health:** `/health/live` (process up) and `/health/ready` (Firestore reachable, knowledge index loaded, LLM configured or deterministic mode stated, sensor model warmed). Drop the hard-coded `"stage": 6`; report version and git SHA. Replace deprecated `@app.on_event("startup")` with a lifespan handler.
6. **Logs:** JSON logs with a request-id middleware; each agent run logs `run_id`, node, latency, retries, reroutes and outcome. Remove token/env dumps from `firebase_auth.py` startup logging.
7. **Rate limits:** `slowapi`, e.g. 10/min per user on `/api/agents/request` and `/run`, 60/min elsewhere; return 429 with `Retry-After`. Cap request text length.
8. CORS from env only; remove the hard-coded list.

**Done when:** `docker compose up` serves the API with `/health/ready` green; CI is green on a PR; the Render URL answers `/health/ready`; `grep -r sqlalchemy backend` returns nothing.

### Phase 9. First-visit guided tutorial (≈1h)

**Files:** `frontend/src/features/tour/{TourProvider.tsx,steps.ts}` (new), `frontend/package.json` (`driver.js`, MIT, small), `frontend/src/features/shared/Navbar.tsx`, `RequestBox.tsx`, `AgentPanel.tsx`, `ClaimsPage.tsx`, `frontend/src/i18n/{en,hi,mr}.ts`.

1. Add `data-tour="..."` anchors to the request box, agent timeline, grounding checklist, approval buttons and citation chips.
2. Steps: (1) “Ask in plain words”, prefill a sample request; (2) submit and watch the plan and each agent light up in the trace; (3) see the grounding checks; (4) approve in the claims queue (explains maker-checker); (5) read the cited answer and open a citation.
3. Starts automatically on an insurer's first visit (`localStorage` key `fs_tour_v1_done:<uid>`), with **Skip** on every step and **Replay tour** in the Navbar help menu. Uses demo data so it never touches real claims; the tour approval step uses a sandbox run.
4. Strings in English, Hindi and Marathi, matching the existing i18n.

**Done when:** a fresh insurer login gets the tour, Skip ends it and it does not come back, Replay starts it again, and it works at mobile width.

### Phase 10. Architecture diagram, README, demo script, rename to ClaimPilot (≈45m)

**Files:** `docs/architecture.md` (Mermaid source + exported PNG), `README.md`, `docs/DEMO.md`, `docs/EVALS.md`, plus the files named in task 4.

1. Diagram: request → intake → planner → tools (weather, engine, retriever) → grounding → compliance → human interrupt → structured response; with Firestore, checkpointer, eval runner, CI/deploy.
2. README opens with the brief-to-code table (like §1, now all ✓ with file links), a 60-second quick start (`docker compose up`), live URLs, the eval scores from `results/latest.json`, and an honest limitations section (payments simulated, IMD data limited to Maharashtra 2026, etc.).
3. `DEMO.md`: a 5-minute script with exact requests to type, what to point at (reroute, citation, grounding failure caught, maker-checker refusal), and a fallback path if the LLM or the network is down.
4. Rename to **ClaimPilot** everywhere: README title, `FastAPI(title=...)` in `main.py`, the `service` field in the health responses (`paratrust-api` today), `frontend/index.html` title, Navbar/landing text and the i18n files, package names, Docker image and Render service names. Demo account emails (`@paratrust.dev`) change only together with `seed_demo_accounts.py`, `DEMO_ROLES` in `frontend/src/config/constants.ts` and the Firebase accounts. Deploy URLs (`farm-settle-*`) can stay until you redeploy under a new name.

**Done when:** a reviewer can go from README to a running demo in under 5 minutes, and every brief requirement links to code and to an eval metric.

---

## 4. One-day schedule

About 12 hours of work. Clock times are offsets from when you start.

| Block | Time | Work | Commit message |
|---|---|---|---|
| 0 | 0:00–0:15 | Run `pytest` to record the baseline (note tests already failing); create branch `upgrade/agentic` | — |
| 1 | 0:15–1:30 | Phase 1 security | `security: lock rules, claim-based roles, honest payments, maker-checker` |
| 2 | 1:30–2:00 | Phase 8 step 1 only: dead-code removal (cuts noise before the big changes) | `chore: remove TS backend and SQLAlchemy layer` |
| 3 | 2:00–3:15 | Phase 2 intake + weather tool | `agents: free-text intake and weather tool` |
| 4 | 3:15–4:45 | Phase 3 RAG (have the PDFs downloaded before this block) | `knowledge: BM25 retriever with citations` |
| — | 4:45–5:15 | Break | |
| 5 | 5:15–6:30 | Phase 4 state refactor + planner + reroutes | `agents: planner, conditional routing, retries` |
| 6 | 6:30–7:15 | Phase 5 grounding | `agents: claim-level grounding checks` |
| 7 | 7:15–8:15 | Phase 7 timeouts, checkpoint, interrupt | `agents: checkpointed resume and human interrupt` |
| 8 | 8:15–9:30 | Phase 6 evals + dashboard (after 4/5/7 so it measures the final graph) | `evals: 30-case set, metrics, dashboard` |
| 9 | 9:30–10:30 | Phase 8 rest: Docker, CI, deploy, health, logs, rate limits | `ops: docker, CI, deploy, health, logs, rate limits` |
| 10 | 10:30–11:30 | Phase 9 tutorial | `ui: first-visit guided tour` |
| 11 | 11:30–12:15 | Phase 10 docs, then a full demo rehearsal on the deployed URL | `docs: architecture, README, demo; rename to ClaimPilot` |

Two deliberate reorderings of the agreed phase order, both small: dead-code removal moves up to block 2, and evals (Phase 6) run after Phase 7 so the eval set exercises timeouts and resume too. Everything else follows the agreed order.

**Cut line if the day runs short** (drop from the bottom, keep the brief covered): tour animation polish → eval trend chart → Firestore checkpointer (keep SQLite) → embeddings (keep BM25) → second-approver rule for large claims (keep the simple “not the same person” check). Never cut: Phase 1, intake, RAG with citations, grounding, offline evals, Docker + health checks.

## 5. Things to have ready before starting

- RWBCIS and PMFBY operational guideline PDFs saved into `backend/knowledge/`.
- An LLM key (Groq free tier is already the default in `.env.example`) for live evals; offline evals need none.
- Firebase CLI logged in, for deploying the new rules and running the emulator.
- Render and Vercel access, and a GitHub repo for CI.

---

## 6. Interfaces shared between work streams (fixed; build against these)

**Request agent, Python:** `from app.services.agents import run_request`
`run_request(text: str, *, farms=None, get_policy=None, paid_for_policy=None, claim_exists=None, get_claim=None, create_claim_once=None, narrate=None, chat=None, weather=None, retriever=None, thread_id=None) -> dict`.
All keyword arguments are optional injections (tests and evals pass fakes; `chat` replaces the LLM JSON call, `weather` replaces the weather tool). Without an LLM key everything runs deterministically.

**Request agent, HTTP:** `POST /api/agents/request` with body `{"text": "..."}` (insurer/admin). Returns the same dict.
Approval: `POST /api/agents/runs/{id}/decision` with `{"approve": [farm_id, ...], "reason": "..."}` resumes the paused run. Resume after a failure: `POST /api/agents/runs/{id}/resume`.

**Response shape (keys always present):**
`id, created_at, request` (parsed: `intent, district, date_from, date_to, policy_ids, farm_ids, claim_id, rainfall_mm_hr, question, missing_fields, confidence, parser`), `status` (`completed | needs_clarification | out_of_scope | awaiting_human | blocked | failed`), `approval_status` (`awaiting_human | blocked | no_claims | not_applicable`), `plan` (list of step names), `route` (steps actually run, in order), `answer` (`{text, citations: [chunk_id], unanswerable, source}`), `citations` (list of `{chunk_id, doc_id, title, page, section, text}`), `recommendations`, `compliance`, `grounding` (`{score, passed, claims: [{farm_id, passed, checks: [{name, passed, detail}]}], answer: {passed, checks}}`), `weather` (`{source, peak_mm_hr, daily_mm, ...}` or null), `trace`, `errors`, `reroutes`, `retries`, `elapsed_ms`, `llm`.

Intents: `investigate_event | explain_claim | policy_question | portfolio_exposure | out_of_scope`.

**Knowledge search:** `from app.services.knowledge.retriever import search` — `search(query, k=6) -> list[chunk]`; `GET /api/knowledge/search?q=...`.

**Frontend:** the request page is `/insurer/assistant` (`frontend/src/features/insurer/assistant/AssistantPage.tsx`). Tour anchors on it: `data-tour="request-box"`, `"sample-requests"`, `"agent-plan"`, `"agent-trace"`, `"grounding"`, `"citations"`, `"approve-button"`.
