# Running and deploying ClaimPilot

## What runs where

| Piece | Local | Cloud |
|---|---|---|
| API (FastAPI) | `docker compose up` → http://localhost:8000 | Render web service from `backend/Dockerfile` |
| Web app (React) | `docker compose up` → http://localhost:8080 (nginx, proxies `/api`) | Render static site, or Vercel as before |
| Data | Firestore (your Firebase project) | same |

Secrets never go into git or an image. `.env`, `firebase-credentials.json` and other key files are in
`.gitignore` and in both `.dockerignore` files; they are passed at run time as environment variables.

## Local, with Docker

```bash
cp backend/.env.example backend/.env       # fill in FIREBASE_*, optional LLM_API_KEY (Bedrock) and LLM_FALLBACK_API_KEY (Gemini)
cp frontend/.env.example frontend/.env     # fill in VITE_FIREBASE_*
docker compose --env-file frontend/.env up --build
curl localhost:8000/health/ready           # 200 when Firestore and the knowledge index are OK
```

Prefer the service-account JSON file to `FIREBASE_*` variables? Put it at `backend/firebase-credentials.json`,
leave `FIREBASE_PROJECT_ID` unset, and run
`docker compose -f docker-compose.yml -f docker-compose.credentials.yml --env-file frontend/.env up --build`.
The file is mounted read-only at run time, never copied into the image.

## Local, without Docker

```bash
cd backend && pip install -r requirements.txt && LOG_FORMAT=text uvicorn app.main:app --reload
cd frontend && npm ci && npm run dev        # http://localhost:5173, proxies /api to :8000
```

## Checks before you push (what CI runs)

```bash
cd backend
python -m pytest tests -q
python -m pytest evals/tests -q
python -m evals.run_evals --adapter inprocess --enforce   # offline, ~5 s, exits 1 if a gate in evals/thresholds.json is missed
cd ../frontend && npm ci && npm run build
```

`.github/workflows/ci.yml` runs these on every pull request and push to `main`, uploads the eval
dashboard as a build artifact, then builds both Docker images (not pushed). CI needs no secrets.

## Deploy to Render

1. Push the repo to GitHub (CI must exist on `main` for `autoDeployTrigger: checksPass`).
2. Render dashboard → **New → Blueprint** → pick the repo. It reads `render.yaml` and creates
   `claimpilot-api` (Docker) and `claimpilot-web` (static site).
3. Render asks for every `sync: false` value once:
   - API: `FIREBASE_PROJECT_ID`, `FIREBASE_PRIVATE_KEY_ID`, `FIREBASE_PRIVATE_KEY` (paste with the `\n`s, it is
     unescaped at start-up), `FIREBASE_CLIENT_EMAIL`, `FIREBASE_CLIENT_ID`, `FIREBASE_CLIENT_CERT_URL`,
     `LLM_API_KEY` (optional, a Bedrock API key), `LLM_FALLBACK_API_KEY` (optional, a Gemini key), `CLOUDINARY_URL`, and `CORS_ORIGINS` as a JSON list holding the web app's URL.
   - Web: `VITE_API_URL` = the API's URL (e.g. `https://claimpilot-api.onrender.com`) and the `VITE_FIREBASE_*` web config.
4. After the first deploy, add the web app's URL to Firebase → Authentication → Authorized domains.
5. Check: `curl https://<api>.onrender.com/health/ready`.

Render only routes traffic to a new deploy once `/health/ready` answers 200, so a deploy with bad
Firebase credentials stays on the old version instead of going live.

Keeping the frontend on Vercel instead: delete the `claimpilot-web` block, set the same `VITE_*`
variables in Vercel, and put the Vercel URL in the API's `CORS_ORIGINS`.

Free-plan limits: the instance sleeps after 15 minutes idle (first request then takes ~1 minute),
has 512 MB of memory (hence `WEB_CONCURRENCY=1`), and its disk is wiped on every deploy, so agent
checkpoints only survive until the next deploy.

To keep the free API awake, add an UptimeRobot **HTTP(s)** monitor on
`https://<api>.onrender.com/health/keepalive` every 5 minutes. It answers GET and HEAD with 200 and checks
nothing else, so it is cheap and is left out of the access log. (Render's free plan allows 750 instance
hours a month, enough for one service running all month.) A paid plan can add a disk mounted at `/app/checkpoints`.

## LLM: Amazon Bedrock (Nova Lite), Gemini as fallback

The agents' explanations and Hindi/Marathi translations use Amazon Nova Lite on Bedrock, called through the
Converse API (`POST {LLM_BASE_URL}/model/{LLM_MODEL}/converse`) with a Bedrock API key as a Bearer token,
so no boto3 or AWS access keys are needed. Nova Lite has no Chat Completions support on Bedrock, which is why
`LLM_PROVIDER=bedrock` selects the Converse format. Mumbai (`ap-south-1`) serves Nova Lite through the APAC
cross-region profile `apac.amazon.nova-lite-v1:0`.

1. AWS console → region **Asia Pacific (Mumbai)** → Amazon Bedrock → **Model catalog** → Amazon Nova Lite:
   check it is available to the account (Amazon models are enabled by default in most accounts).
2. Bedrock → **API keys** → **Generate long-term API key**, pick an expiry (e.g. 90 days) and copy it once.
   Short-term keys last at most 12 hours, so they are unsuitable for Render.
3. Set `LLM_API_KEY` to that key locally (`backend/.env`) and on Render. The other `LLM_*` values are in
   `render.yaml` and `.env.example`.
4. Optional: set `LLM_FALLBACK_API_KEY` to a Gemini key. When Bedrock errors or its circuit breaker is open,
   the call goes to Gemini; if both fail, the agents use templated text.

Check: `/health/ready` reports `"llm": {"mode": "llm"}`, and `/api/agents/status` shows the provider, model, fallback and the model that last answered.
To go back to Gemini only, set `LLM_PROVIDER=openai` and put the Gemini values in `LLM_BASE_URL`,
`LLM_MODEL` and `LLM_API_KEY`.

## Operating it

**Health.** `/health/live` says the process is up. `/health/ready` checks Firestore (a 3 s read) and the
knowledge index, and reports the LLM mode (`llm`, `deterministic` or `breaker_open`) and whether the
sensor model has warmed; it answers 503 when Firestore or the index is down. Both report `version` and
`git_sha` (Render sets `RENDER_GIT_COMMIT`; Docker builds take `--build-arg GIT_SHA=...`).
`/health` and `/api/health` remain as aliases of the live check.

**Logs.** One JSON object per line on stdout: `ts`, `level`, `logger`, `msg`, `request_id`, plus any
`extra=` fields. Each request gets an id (or keeps a valid incoming `X-Request-ID`), which is returned
in the `X-Request-ID` response header and stamped on every log line written while handling it. One
`claimpilot.access` line per request carries method, path, status and `duration_ms`; health probes are
not logged. `LOG_FORMAT=text` gives readable lines locally; `LOG_LEVEL` sets the level.

**Rate limits.** `POST /api/agents/request` and `POST /api/agents/run` allow `AGENT_RATE_LIMIT`
(default `10/minute`) per caller and `AGENT_IP_RATE_LIMIT` (default `30/minute`) per client IP; over the
limit the API answers 429 with `Retry-After`. Counters live in each worker's memory: fine for one
instance, move them to Redis before running several. Set either to `off` to disable.
