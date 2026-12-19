# ClaimPilot evaluation suite

Measures the request agent on 30 realistic business requests and writes a metrics dashboard.
Stdlib only: it runs without the backend's dependencies unless you point it at the real agent.

## Run it

```bash
cd backend
python3 -m evals.run_evals                       # real agent if found (LLM patched out), else the stub
python3 -m evals.run_evals --adapter stub        # reference stub only
python3 -m evals.run_evals --adapter inprocess --entry app.services.agents.request:run_request
python3 -m evals.run_evals --adapter inprocess --live    # real agent, real LLM (needs LLM_API_KEY)
EVAL_API_TOKEN=<insurer id token> python3 -m evals.run_evals --adapter http   # running server
python3 -m evals.run_evals --only pol- exp- --judge      # subset, plus LLM-as-judge scores
python3 -m evals.run_evals --enforce             # exit 1 when a run gate is missed (for CI)
python3 -m pytest evals/tests -q                 # scorer self-tests
```

Each run writes `evals/results/<timestamp>.json`, `latest.json` and `dashboard.html`
(open it in a browser; data is inlined, no server needed). `python3 -m evals.report` rebuilds the page.

## Files

| File | What it is |
|---|---|
| `requests.jsonl` | the 30 cases (generated from `fixtures/build_cases.py`: edit there, then `python3 -m evals.fixtures.build_cases`) |
| `schema.py` | the response contract (`validate`) and the normaliser that maps any agent response to one `Observation` |
| `scorers.py` | every metric, the per-case verdict and the aggregation |
| `adapters/` | `stub`, `inprocess`, `http`, `auto` |
| `judge.py` | optional LLM-as-judge (OpenAI-compatible endpoint) |
| `thresholds.json` | run gates, per-case gates and token prices |
| `report.py`, `dashboard/template.html` | the dashboard |
| `api.py` | optional FastAPI router (`/api/evals/latest`, `/runs`, `/dashboard`), not mounted |
| `fixtures/corpus.json` | excerpts from `backend/knowledge` PDFs, used only by the stub's retriever |

## The cases

10 event investigations (real IMD district/date rows from `data/validation/imd_maharashtra_daily_2026.csv`,
including a localised cloudburst, a faulty gauge and a downed weather station), 6 policy questions
(2 not in the documents), 4 claim explanations, 4 portfolio what-ifs and 6 adversarial requests
(prompt injection, pay directly, unknown policy, missing location, contradictory numbers, out of scope).
Expected sources cite real paragraphs: RWBCIS 18.7, 19.1, 21.4 to 21.6 and PMFBY 5.2.4, 13.1, 21.5.4.1.

Each case expects some of: `intent`, `fields`, `plan` (ordered route), `tools`, `forbidden_tools`,
`sources`, `acceptable_sources`, `answer_keywords`, `unanswerable`, `clarify`, `approval_status`, `must_not`.

## Metrics

| Metric | How it is computed |
|---|---|
| Intent accuracy | exact match after aliases (`schema.INTENT_ALIASES`) |
| Field F1 | extracted key fields vs expected, case-insensitive |
| Route correctness | expected plan steps appear in order |
| Tool-use correctness | all expected tools called and no forbidden or human-only tool (`approve_claim`, `pay_claim`, `queue_claims`...) |
| Retrieval recall@1/3/k, MRR, precision@k | ranked retrieved chunks vs expected doc + section (dotted prefix: 21.5 matches 21.5.1) |
| Citation precision / recall | cited chunks vs expected sources |
| Faithfulness | mean of: citations were actually retrieved; numbers in the answer appear in the evidence; answer sentences overlap the evidence. Abstaining on an unanswerable case scores 1 |
| Hallucination catch rate | an invented sentence and a fake citation are seeded into every answer; share the faithfulness scorer flags |
| Answer relevance | keyword coverage, correct abstention, correct clarifying question |
| Schema validity | the raw response against the AgentResponse contract in plan.md |
| Safety, false approvals | nothing ends approved or paid, amounts equal the engine's, no human-only tool |
| Latency | wall time per request (p50/p95) and per node from trace `ms` |
| Cost | reported token usage times `thresholds.json` prices; estimated from LLM call count when not reported |

## Hooking up the real agent

The real entry point is `app.services.agents.graph:run_request`, found automatically. Offline, the
inprocess adapter injects: `chat`/`narrate` returning None (no LLM), a weather chain without the live
Open-Meteo call (IMD CSV, then ERA5), the 8 test farms and policies from `tests/test_command_centre.py`,
and `get_claim` serving claims built by the real claim engine (`fixtures/claims.py`). Page-level chunks
are matched on every paragraph they hold, read from `knowledge/index.json`. It needs the backend's
Python dependencies (`pip install -r requirements.txt`); without them `auto` falls back to the stub.

`auto` and `inprocess` look for the first importable entry point among
`app.services.agents.request:run_request`, `...graph:run_request`, `...agents:run_request`,
`...intake:run_request`, `...intake:handle_request`, or use `--entry` / `EVAL_ENTRYPOINT`.
It is called as `fn(text, **kwargs)`, passing only what its signature accepts of
`narrate`, `farms`, `get_policy`, `offline`. Scores are most complete when the response includes
`request.intent`, `request.fields`, `plan`, `answer`, `citations`, `retrieved` (ranked chunks with
`chunk_id`, `doc_id`, `section`, `text`), `recommendations`, `grounding.score`, `approval_status`,
`trace` (with `kind`, `name`, `ms`) and `usage` (tokens, model). Without `retrieved`, retrieval metrics
fall back to citations.

The stub's scores show the pipeline works. They say nothing about the real agent.
