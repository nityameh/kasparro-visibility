# Kasparro AI Visibility Analysis

Backend that turns 50 prompts and 150 saved AI answers (ChatGPT, Gemini, Google AI Mode)
into transparent visibility scores, evidence-backed diagnostics and prioritised remedies,
with a human review gate that controls export.

> **Status: Phase 1 complete** (ingest, analysis engine, resumable runner, API for datasets/analyses).
> Phase 2 (reports, review, expiry, export gate) and Phase 3 (evaluation, findings) are not built yet.
> See `docs/VERIFICATION.md` for test results and unexpected findings.

## Setup (Windows PowerShell; Python 3.11+)

```powershell
py -3 -m venv .venv
.venv\Scripts\python -m pip install -r requirements.txt
copy .env.example .env          # then edit the two tokens; never commit .env
```

The supplied pack stays **outside** this repo (default `PACK_DIR=../Kasparro_AI_Engineer_Experienced`).
The database is created and migrated automatically on start (`DATABASE_PATH`, default `var/kasparro.db`).

## Run, test

```powershell
.venv\Scripts\python -m uvicorn app.main:create_app --factory --reload
# interactive API docs: http://127.0.0.1:8000/docs      health: http://127.0.0.1:8000/health
.venv\Scripts\python -m pytest -q                       # software tests (109), no model needed
```

## Model modes (`LLM_MODE` in `.env`, or `"mode"` per analysis request)

| Mode | What it is | Keyless | Quality evidence |
|---|---|---|---|
| `stub` | deterministic keyword baseline (also the evaluation baseline) | yes | none; naive by design |
| `replay` | serves previously recorded real-model outputs from `REPLAY_PATH` | yes | **mechanics only**; a request with no recording FAILS visibly |
| `live_local` | real local model through Ollama (`OLLAMA_MODEL`, default `qwen2.5:7b`) | yes (local) | the only mode that measures model quality |

Switch to the real model: `ollama pull qwen2.5:7b`, set `LLM_MODE=live_local`, restart.
**Timing on this project's machine (CPU only): about 105 s per response**, so a full 150-response live run is
roughly 4-5 hours. Plan for subsets (see decision note). Every result and trace is labelled with its execution mode.
`live_hosted` is deliberately not wired: it needs access approved by the hiring team.

## Example requests (analyse; review steps arrive in Phase 2)

Tokens are the values in `.env`. Roles come from server config only; a role in a header or body is ignored.

```powershell
$A = @{ Authorization = "Bearer <ANALYST_TOKEN>" }
$B = "http://127.0.0.1:8000"

# 1. Import the pack (idempotent: 201 first time, 200 afterwards)
$ds = Invoke-RestMethod -Method Post -Uri "$B/datasets" -Headers $A
$ds | Select dataset_id, prompt_count, response_count, citation_count, error_count

# 2. Start an analysis (202, runs in the background; the same dataset+config returns the existing run)
$an = Invoke-RestMethod -Method Post -Uri "$B/analyses" -Headers $A -ContentType application/json `
      -Body (@{ dataset_id = $ds.dataset_id; mode = "stub" } | ConvertTo-Json)

# 3. Poll status: eligible / successful / failed / skipped counts, coverage, execution mode
Invoke-RestMethod -Uri "$B/analyses/$($an.analysis_id)" -Headers $A

# 4. Inspect results (paginated, bounded; filter by status or engine) and one result's evidence + trace
Invoke-RestMethod -Uri "$B/analyses/$($an.analysis_id)/results?engine=gemini&limit=10" -Headers $A
Invoke-RestMethod -Uri "$B/analyses/$($an.analysis_id)/results/<response_id>" -Headers $A

# 5. Re-queue only the failed responses (completed results are never recomputed)
Invoke-RestMethod -Method Post -Uri "$B/analyses/$($an.analysis_id)/retry" -Headers $A
```

curl equivalent: `curl -X POST -H "Authorization: Bearer <ANALYST_TOKEN>" http://127.0.0.1:8000/datasets`

## How it is put together

```
app/api        auth (token -> role from config), structured errors, routes
app/ingest     validation + content-hash idempotent import, partial-failure reporting
app/analysis   rules (mentions), providers (ollama/replay/stub/fault), structured call + retry,
               verifier, scoring_v1, per-response pipeline, resumable runner, background executor
app/db         SQLite schema (migrations/001_core.sql), connection + BEGIN IMMEDIATE transactions
tests/         software tests with scripted providers (mechanics, not model quality)
scripts/       live_sample.py - smoke-test the real model on a tiny fixed sample
docs/          TIMELOG.md, VERIFICATION.md (results + unexpected findings)
```

Principle: the model proposes, deterministic code verifies. Presence is decided by text rules; every evidence
quote must appear verbatim near a mention; unsupported claims are dropped and flagged; a failed analysis has no
score (never a zero).

### Scoring (`scoring_v1`, 0-100 per response)

| Component | Points | Observable when |
|---|---|---|
| mention | 25 | always |
| recommendation | 35 | always |
| position | 15 | a numbered-list rank was verified |
| no negative framing | 15 | Kasparro is mentioned |
| own-domain (kasparro.com) citation | 10 | always (support not inspected) |

Unobservable components are excluded and the score is rescaled over observable weight; `coverage` is stored beside
every score. Aggregates must always be split by branded / unbranded prompts and show denominators.

### Reliability limits (honest)

* The database gives exactly-once *recording* per (response, config). It cannot give exactly-once *model execution*:
  a crash after the model returns but before the result commits re-runs that call on resume (billed twice if hosted).
* Single-process assumption: startup releases jobs orphaned by a dead process.
* Text that names Kasparro beside a recommendation cue cannot be told apart from a genuine recommendation.
