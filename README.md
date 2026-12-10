# Kasparro AI Visibility Analysis

Backend that turns 50 prompts and 150 saved AI answers (ChatGPT, Gemini, Google AI Mode)
into transparent visibility scores, evidence-backed diagnostics and prioritised remedies,
with a human review gate that controls export.

> Status: Phase 0 (scaffold). Full setup, commands and example requests will be filled in as phases land.

## Quick start (current)

```powershell
py -3 -m venv .venv
.venv\Scripts\python -m pip install -r requirements.txt
copy .env.example .env
.venv\Scripts\python -m uvicorn app.main:app --reload
# http://127.0.0.1:8000/health   and   http://127.0.0.1:8000/docs
.venv\Scripts\python -m pytest -q
```

## Layout

```
app/api        routes, auth, error handlers
app/ingest     loader + validators
app/analysis   rules, LLM adapter (live_local / replay / stub), verifier, scorer, runner
app/review     state machine, expiry, export gate
app/report     diagnostics + remedies builder
app/db         schema + connection helpers
eval/          hand labels, grader, baseline-vs-LLM comparison
tests/         software tests (fake providers) - separate from model-quality eval
docs/          time log, decision note
```

The supplied data pack lives **outside** this repo and is never committed.
