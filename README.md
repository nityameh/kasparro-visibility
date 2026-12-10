# Kasparro AI Visibility Analysis

Backend that turns 50 prompts and 150 saved AI answers (ChatGPT, Gemini, Google AI Mode)
into transparent visibility scores, evidence-backed diagnostics and prioritised remedies,
with a human review gate that controls export.

> **Status: all three phases built** (ingest, analysis engine, resumable runner, reports, review, expiry, export gate,
> labelled evaluation, generated findings, decision note). Not done: see "Omissions" in `docs/DECISION_NOTE.md`.
> `docs/VERIFICATION.md` has test results, measured numbers and every unexpected finding.
> Deliverables: `output/analysis_output.json` (scores, coverage, 3 diagnostics, 3 remedies; a DRAFT, not human-reviewed),
> `docs/DECISION_NOTE.md`, `eval/` (hand labels, runner, results), `docs/TIMELOG.md` (to be filled by the candidate).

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
.venv\Scripts\python -m pytest -q                       # software tests (180), no model needed
.venv\Scripts\python scripts\smoke.py                   # keyless end-to-end check against a real server: 29 steps, ~10 s
.venv\Scripts\python scripts\smoke.py --fixture         # same, using the built-in controlled fixture instead of the pack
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

## Example requests: analyse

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

## Example requests: edit > submit > approve/reject > export

```powershell
$A = @{ Authorization = "Bearer <ANALYST_TOKEN>" };  $R = @{ Authorization = "Bearer <REVIEWER_TOKEN>" }
$id = $an.analysis_id            # a COMPLETED analysis (status = completed)

# 1. Create a report (draft v1; computed aggregates filled in). request_id makes the call idempotent.
$rep = Invoke-WebRequest -Method Post -Uri "$B/reports" -Headers $A -ContentType application/json `
       -Body (@{ analysis_id = $id; request_id = "run-1" } | ConvertTo-Json)
$rid = ($rep.Content | ConvertFrom-Json).report_id;  $etag = $rep.Headers["ETag"]      # e.g. "v1-r0"

# 2. Edit (analyst). If-Match is mandatory; evidence must be a verbatim excerpt of the cited response.
$body = @{ summary = "..."; diagnostics = @(@{ id="D1"; kind="loss"; title="..."; recorded_pattern="..."
           possible_explanation="..."; test_to_confirm="..."
           evidence = @(@{ response_id="<response_id>"; excerpt="<exact text from that answer>" }) })
           remedies = @(@{ id="R1"; priority=1; problem="..."; supporting_diagnostics=@("D1"); action="..."
           expected_benefit="..."; effort="low"; uncertainty="..."; validation_step="..." }) } | ConvertTo-Json -Depth 8
$e = Invoke-WebRequest -Method Patch -Uri "$B/reports/$rid" -Headers ($A + @{ "If-Match" = $etag }) -ContentType application/json -Body $body
$etag = $e.Headers["ETag"]

# 3. Submit (freezes this version for review)
Invoke-RestMethod -Method Post -Uri "$B/reports/$rid/submit" -Headers ($A + @{ "If-Match" = $etag })

# 4. Review (reviewer): approve or reject ONE explicit version, with a comment
Invoke-RestMethod -Method Post -Uri "$B/reports/$rid/decision" -Headers $R -ContentType application/json `
  -Body (@{ version = 1; decision = "approve"; comment = "evidence matches the cited responses" } | ConvertTo-Json)

# 5. Export (refused unless approved, unexpired, and the requested version). Older approved versions: ?version=N
Invoke-RestMethod -Uri "$B/reports/$rid/export" -Headers $A
Invoke-RestMethod -Uri "$B/reports/$rid/events" -Headers $A        # audit trail
```

## Review rules (enforced server-side; the API reference is at `/docs`)

| Rule | Behaviour |
|---|---|
| Roles | analyst: create/edit/submit. reviewer: decide only. Both: read/export. Role comes from the token mapping in server config; a role/actor in a header, query or body is ignored or rejected. Identical tokens refuse to start; an unset token cannot authenticate. |
| Freeze | Submitting freezes the version. The database itself (triggers) refuses to change a submitted/approved/rejected version, to skip states, or to delete versions or audit events. |
| Edit after submit/approve | Never mutates the frozen version: creates the next draft (`v+1`). Editing a *submitted* version **withdraws** it (a reviewer must not approve superseded content). An *approved* version keeps its approval, for that exact version only. `PATCH {}` on a frozen version simply reopens it as a new draft. |
| Conflicting edits | Optimistic concurrency: send the ETag you read (`If-Match: "v1-r0"`). Stale -> `412` with the current ETag; missing -> `428`. **First writer wins; no auto-merge.** Re-read and re-apply. |
| Decisions | Name an explicit version. One conditional update: only a pending, unexpired submission can be decided, and only once. A repeated or concurrent second decision gets `409 not_pending`. A comment is required. The submitter cannot decide their own submission. |
| Review expiry | A submission undecided after `REVIEW_EXPIRY_HOURS` (default 72) is **expired**: decisions are refused (`409 review_expired`) and it is **never auto-approved**. The analyst reopens and resubmits. |
| Approval validity | An approval authorises export for `APPROVAL_VALIDITY_HOURS` (default 168). After that, export is refused (`409 approval_expired`) until re-reviewed. |
| Export | Latest version must be approved and unexpired. If the latest is a newer draft/pending/rejected, export of the latest is refused as `stale` and lists the older approved versions; an older approved version is exportable only with an explicit `?version=N` and is marked `superseded: true`. |
| Restart | State and deadlines are stored timestamps compared with the server clock, so pending reviews, approvals and expiry all survive a restart. |
| Evidence integrity | Every diagnostic must cite response IDs in the analysed dataset with an excerpt that appears in that response; every remedy must cite existing diagnostics. Checked on edit and again at submit. Computed sections (coverage, aggregates) cannot be edited. |

## Evaluation (labelled cases, baseline vs model, one command)

```powershell
.venv\Scripts\python -m app.evaluation.run                         # baseline + model replayed from recordings -> eval\results\latest\report.md
.venv\Scripts\python -m app.evaluation.run --model-mode none       # keyless: baseline + deterministic checks only
.venv\Scripts\python -m app.evaluation.run --model-mode live_local # real local model on the labelled cases (about 35-40 min on CPU), records outputs
```

* `eval/gold_v1.jsonl`: 29 hand-labelled cases (7 `tune`, 19 `final`, 3 synthetic `edge`), each with verbatim evidence that the
  grader re-checks against the source. The `final` split was never used to change code or prompts. One labeller; see the file header.
* `eval/score_cases_v1.json`: 12 hand-calculated score examples checked against `compute_score`, separately from model quality.
* The report gives per-label precision/recall, a confusion matrix, eligible/successful/failed/skipped counts (a failure counts as a
  miss), every disagreement with the gold labels, and the limits of the grader. A model never grades a model.
* Replay recordings (`replay/recordings.jsonl`) are **not in the repository**. Without them the `model (replay)` system fails visibly
  ("no recording") and the report says so; the baseline and arithmetic checks still run. To produce your own: run the live command above.
* Other commands: `python scripts/run_live_analysis.py [live_local|replay]` (full analysis, resumable, writes the database),
  `python scripts/record_missing.py` (fill recordings), `python scripts/live_eval_extras.py fix|repeat` (live re-check and repeatability),
  `python scripts/build_findings.py --db var/final.db --analysis-id ID` (draft findings from stored results; validates every number and quote).
* Prompt categories: `app/report/category_v1.json` (hand-assigned intent, 6 classes) plus a computed branded flag.

Prompt/response data stays out of Git (see `.gitignore`); `eval/gold_v1.jsonl` holds only short excerpts, so keep this repository private.

## How it is put together

```
app/api        auth (token -> role from config), structured errors, routes
app/ingest     validation + content-hash idempotent import, partial-failure reporting
app/analysis   rules (mentions), providers (ollama/replay/stub/fault), structured call + retry,
               verifier, scoring_v1, per-response pipeline, resumable runner, background executor
app/report     report content schema (computed vs editable parts), deterministic aggregates, categories, claim checks
app/evaluation gold loader + integrity checks, metrics, harness (baseline vs model), report writer, CLI
app/review     version/review state machine, expiry, export gate (no HTTP code)
app/db         SQLite schema (migrations 001 core, 002 reports/review), connection + BEGIN IMMEDIATE transactions
tests/         software tests with scripted providers (mechanics, not model quality)
scripts/       live run, record_missing, live_eval_extras, build_findings, live_sample
eval/          gold labels, hand-computed score cases, generated results
output/        analysis_output.json (draft findings for human review)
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

### Counting and deduplication rules

* **One response = one observation.** `answer_text` and `answer_markdown` are two views of the same answer: both are stored,
  only `answer_text` is analysed, and they are never counted twice.
* **Prose vs sources.** A brand mention counts only in the answer prose: URL spans and the appended `[n] https://...` sources block
  are excluded (a name inside a link is not a mention).
* **Citations.** Every supplied citation row is stored unchanged (`citation_id`, order, type, URL with fragments and tracking
  parameters intact). The own-domain signal is one yes/no per response: a kasparro.com URL that appears inline and again in the sources
  panel counts once for that response. The same URL in another answer counts for that answer too (it is a separate observation).
  Domain match is on the host (`kasparro.com` or a subdomain), so a third-party page *about* kasparro.com (for example a site-checker URL) is not own-domain.
  Citation presence is observable; whether the source supports the claim was **not** inspected.
* **Denominators.** Rates use successful analyses; failed and skipped responses are counted separately and never as absence or zero.

### Reliability limits (honest)

* The database gives exactly-once *recording* per (response, config). It cannot give exactly-once *model execution*:
  a crash after the model returns but before the result commits re-runs that call on resume (billed twice if hosted).
* Single-process assumption: startup releases jobs orphaned by a dead process.
* Text that names Kasparro beside a recommendation cue cannot be told apart from a genuine recommendation, and the model can be
  talked into labelling an injected instruction as a recommendation (edge case `e03`, a documented known failure).
* The model over-calls `recommended` (measured precision in the evaluation report): do not act on recommendation counts alone.
