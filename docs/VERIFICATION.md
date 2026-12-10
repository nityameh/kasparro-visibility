# Verification log

Running record of what was tested, how, and what happened. Software tests (mechanics)
are kept distinct from model-quality evaluation (see `eval/`). Newest sections at the bottom.

## Unexpected findings

| # | Date | Finding | Impact | Action |
|---|---|---|---|---|
| U1 | 2026-12-10 | `tools/check_pack.py` fails: `Missing file: Assignment.docx`. The folder holds `Assignment - Experience.docx` and `Assignment - Senior.pdf` instead. Neither renamed file's SHA-256 matches the manifest entry for `Assignment.docx` / `Assignment.pdf`. | The two brief documents are not byte-identical to the originals the manifest describes (renamed and/or edited/re-saved). All 13 other manifest entries (data, reference, schemas, fixtures, provenance, tools) match. The docx and PDF text agree with each other. | Data inputs verified intact, so work proceeds. Brief text treated as authoritative-but-unconfirmed. Ask the sender to confirm the brief, or re-extract the original ZIP. Pack folder left unmodified. |
| U2 | 2026-12-10 | Brief says "One calendar days by default" and the PDF filename says "Senior"; `START_HERE.txt` says five calendar days and calls the track "Experienced". | Deadline is ambiguous. | Check the invitation email for the real deadline. |
| U3 | 2026-12-10 | Earlier in planning I stated "nothing is missing" from the pack. That was wrong (see U1). | Corrected. | n/a |
| U4 | 2026-12-10 | `qwen2.5:7b` labelled the sentence "Kasparro is a solid option, though pricing is unclear" as `mentioned`, same as the 1B model. | Definition of "recommended" must be explicit in the prompt, and this sentence is an edge case to label deliberately. | Prompt will define the labels. Add as a labelled edge case. |
| U5 | 2026-12-10 | Exactly 25/50 prompts name Kasparro (001-025); all 50 carry the same production category `ai_shortlisting`. | Mention rates on branded prompts are not comparable with unbranded ones; the old category carries no information. | Split all aggregates branded/unbranded; infer categories ourselves. |
| U6 | 2026-12-10 | Context mismatch (hypothesis, not a conclusion): the brand snapshot says Kasparro was founded in 2026 and positions itself as seller-side infrastructure for AI-mediated commerce (D2C/catalogs). Many prompts ask about "B2B SaaS" or "enterprise software". | Low visibility on those prompts may reflect category mismatch or a very new entity, not weak execution. | State as a hypothesis with a test in the diagnostics; do not assert causes. |
| U7 | 2026-12-10 | Data quality: `answer_text` contains U+FFFD replacement characters (mangled dashes/quotes). `answer_text` differs from `answer_markdown` in 149/150 responses (appended `[n] https://...` sources block). 45 of the 72 matching answers contain "kasparro" inside source-list URLs. | Naive string matching would over-count mentions; quote verification must tolerate mangled characters. | Rules exclude URLs and the sources block; `locate_quote` tolerates non-ASCII and whitespace differences. Tested. |
| U8 | 2026-12-10 | Injection limit found by a failing test: text that names Kasparro beside a recommendation cue is indistinguishable from a genuine recommendation, even inside an injected instruction. | Presence/label decisions cannot judge intent. | Bounded, not solved: output stays schema-bound, evidence must be verbatim, no text can change roles/permissions/export. Documented as a known limit (test `test_injection_naming_the_brand_is_bounded_but_not_judged`). |
| U9 | 2026-12-10 | **Kasparro is absent from all 75 unbranded responses (25 per engine)**; it appears only when the prompt names it. Checked for near-miss spellings and for the name anywhere (incl. source URLs and citation rows): none. | Headline pattern, established by deterministic rules with no model. | Report as recorded pattern; hypotheses (new entity, positioning mismatch) kept separate. |
| U10 | 2026-12-10 | **Wrong-entity answers**: in 3 branded Gemini responses (prompts 014, 022, 025) Gemini answered about "Kaspr" (a different B2B contact-data tool), apparently treating the query as a misspelling. 11 responses overall contain look-alike names. | Branded prompts do not always yield an answer about Kasparro; counted as absent but materially different from "just not mentioned". | Flag `lookalike_names_present` on results; make wrong-entity a named diagnostic. |
| U11 | 2026-12-10 | Position is observable in almost no responses (baseline: rank verified in 0 of 150; 2 candidate ranks dropped by the verifier). All 150 scores are rescaled over observable components. | The position component (15 pts) is nearly inert; scores are comparable but "partial coverage" is the norm, not an exception. | Documented in scoring notes; coverage stored per result. Consider noting in decision note as a design limitation. |
| U12 | 2026-12-10 | My own mistakes caught by tests: (a) hard-coded a wrong character offset in a test; (b) wrote a vacuous assertion (`... or True`) in the retry test; (c) an "injection" test string accidentally contained the brand name; (d) first restart test seeded an inconsistent state. | Tests could have passed while proving nothing. | All four corrected before relying on the results; (b) and (d) were rewritten to assert real behaviour. |
| U13 | 2026-12-10 | The tool-permission classifier blocked two shell commands (a hardware query for RAM/GPU, and a combined diagnostics command). | RAM/GPU still unknown; affects model-size guidance only. | Not worked around. Ask the user for RAM if it matters. |
| U14 | 2026-12-10 | **Local model is CPU-only and slow.** `ollama ps` shows `qwen2.5:7b` at 100% CPU. Measured on one 4,237-char unbranded answer: 105 s total = 60 s reading 1,616 prompt tokens (about 27 tok/s) + 42 s generating 163 tokens (about 3.9 tok/s). First call was 157 s with cold load. | A full 150-response live run is roughly 4-5 hours of CPU. The default `LLM_TIMEOUT_S=120` is too short for CPU inference of long answers (a 10k-char answer needs about 150 s to read plus generation time). | Not started unasked. Options go to the user (full run / mention-bearing subset / labelled eval subset). Raise `LLM_TIMEOUT_S` for live mode (sample script uses 240 s) and consider a smaller `LLM_MAX_OUTPUT_TOKENS`. |
| U15 | 2026-12-10 | One live case (prompt 036, chatgpt, unbranded): the model returned real competitor names (HubSpot AEO, Quattr, AI-Netra, Forzeo, Topify, Ahrefs); the keyword baseline's lexicon would find only Ahrefs. | Early, single-case signal that the model adds value over the baseline for competitor extraction. **Not evidence of accuracy**: n=1, unlabelled, names not yet verified by the grader. | Include in the labelled evaluation; compare baseline vs model on competitors. |
| U16 | 2026-12-10 | The first live-sample background job was killed when the previous session ended and left no output; it was rerun. Live sample completed 5/5 on rerun (plus the first): 6/6 succeeded, 0 timeouts, 0 retries; latencies 106-199 s (one 30 s outlier, probably Ollama's prompt cache from an identical earlier request). | Sample results are incomplete here. | Smoke test only: no prompt tuning has been done and the sample is unlabelled. Verifier visibly dropped an unsupported rank on prompt 003. |

## Step 0 / 1 results

| Check | Command | Result |
|---|---|---|
| Pack integrity (data files) | manual SHA-256 vs `PACK_MANIFEST.json` | 13/13 data/reference/tool files match; 2 brief documents differ (U1) |
| Ollama available | `ollama list` | `qwen2.5:7b` (4.7 GB) + `llama3.2:1b` present |
| Structured output smoke test | `/api/chat` with `format` schema | valid JSON both models; 7B 20.6 s incl. cold load, 1B 8.4 s |
| Health test | `pytest tests/test_health.py` | pass |
| DB schema/migration/transaction tests | `pytest tests/test_db.py` | 16 tests pass (idempotent init, pragmas, FK, enum, failed-result-no-score CHECK, unique result per config, unique analysis per config, rollback, nested-tx refusal, failed migration atomic rollback, bad filename) |
| Full suite after Step 1 | `pytest -q` | **17 passed**, 1 warning (Starlette suggests `httpx2` for TestClient; harmless) |

## Steps 2-6 results

| Step | Check | Result |
|---|---|---|
| 2 Ingest | `tests/test_ingest.py` | 12 pass: clean import; duplicate import writes nothing (same dataset_id, `created=False`); changed content = new dataset; partial failure reports 8 distinct errors with line numbers and keeps valid rows; nothing-valid rejected; run_id mismatch; citation/response mismatch; unknown metadata stays NULL (55 null model_version preserved); raw JSON verbatim; oversize line; error list bounded (800 errors, 500 stored, honest total); **real pack: 50/150/2,439, 0 errors, idempotent re-import** |
| 3 Providers | `tests/test_providers.py` | 25 pass: transient timeout succeeds on attempt 3; permanent timeout bounded at 3 attempts then fails; empty/malformed/schema-invalid/oversize outputs fail with no invented result; non-retryable stops at 1 call; backoff 1s then 2s; replay miss fails (never fabricates); record->replay round trip labelled `replay` + "(recorded)"; Ollama adapter (HTTP mocked) sends schema + temperature 0 + explicit context window, refuses truncated prompts, maps 5xx retryable / 4xx not; mention rules; locate_quote; stub baseline |
| 4 Score/verify/pipeline | `tests/test_scoring_verify_pipeline.py` | 27 pass: 8 hand-computed score cases, ordering absent < negative < neutral < recommended, components preserved with observability; verifier credits only supported claims, downgrades unsupported recommendation, rejects quotes far from any mention, drops wrong rank/negative, model cannot create presence, contradiction of a literal mention is a FAILURE; pipeline: failed = no score, skipped with reason, injection bounded, exceptions contained, config hash changes with mode/model/version |
| 5 Runner | `tests/test_runner.py` | 11 pass: all 150-style accounting; same config reused (no duplicate work), changed config recomputes and keeps both versions; **kill mid-run then resume: only unfinished jobs rerun, no duplicates**; lease expiry reclaim; late worker's write discarded; partial failure keeps valid results, failure has no score; retry re-queues only failures and is idempotent; poison-pill quarantined; completed result never overwritten; model-call trace |
| 6 API | `tests/test_api.py` | 17 pass: 401/403 enforcement; role claims in headers/query/body ignored; identical tokens refuse to start; unset tokens fail closed; import 201 then 200; partial import; 422 shapes; 404s; async lifecycle with counts and mode label; reuse returns 200; pagination bounded (limit 100000 -> 422) and filters; result detail has evidence/components/trace; replay with no recordings fails visibly; retry endpoint; **restart resumes unfinished analysis (4 model calls, not 6)**; real pack end to end |
| Whole suite | `pytest -q` | **109 passed** (health 1, db 16, ingest 12, providers 25, scoring/verify/pipeline 27, runner 11, api 17) |

### Baseline (stub) over all 150 real responses (deterministic, no model)

150 eligible / 150 successful / 0 failed / 0 skipped. By prompt group (branded = prompt names Kasparro):

| Group | Engine | absent | mentioned | recommended |
|---|---|---|---|---|
| branded (25 prompts) | aimode | 0 | 22 | 3 |
| branded | chatgpt | 0 | 18 | 7 |
| branded | gemini | 3 (wrong entity: Kaspr) | 12 | 10 |
| unbranded (25 prompts) | each of aimode / chatgpt / gemini | 25 | 0 | 0 |

Own-domain (kasparro.com) citation present: 14 of 75 branded responses, 0 of 75 unbranded. Negative framing (stub heuristic, unverified): 8 of 75 branded.
These label splits for mentioned vs recommended come from a deliberately naive keyword baseline and are **not** quality-verified; the absent/present split is exact (text rule).

## Phase 2 results: report versions, review, expiry, export gate (2026-12-10)

Tests: **144 passed** (112 before; 32 new in `tests/test_review.py`; `test_db.py` updated for the second migration).

What the 32 tests cover: permissions (spoofed role/actor ignored, reviewer-only decisions, analyst-only edits, self-review refused);
evidence integrity (excerpt must appear in the cited response, remedies must cite existing diagnostics, computed sections not
editable); stale edits (428 / 412, first writer wins, no-op edit does not bump the revision); freeze and immutability (SQL triggers
refuse mutation, illegal transitions and deletes); repeated and concurrent decisions (exactly one wins, one decision event);
export gate (unapproved, rejected, withdrawn, stale latest, explicit older approved version marked `superseded`); review expiry
(never auto-approved, exact boundary, reopen-and-resubmit recovery); approval expiry; restart persistence of pending reviews and
approvals with expiry still enforced; concurrent edit and concurrent submit; audit trail and bounded listings.

Mutation check: removed the status/expiry guard from the decision update in `app/review/service.py` -> **7 tests failed**
(including the concurrent-decision test); restored -> 32 pass. So those tests do detect the defect they claim to.

Real-HTTP smoke test (uvicorn, stub mode, full 150-response dataset): create 201 (ETag `"v1-r0"`, 12 aggregate cells) -> PATCH without
If-Match 428 -> PATCH 200 (`"v1-r1"`) -> stale PATCH 412 -> export before review `not_approved` -> submit -> analyst decision 403 ->
reviewer approve -> repeated decision `not_pending` -> export 200 (`superseded: false`) -> edit after approval creates draft v2 ->
export of latest `stale`, export `?version=1` returns `superseded: true` -> events
`created, edited, submitted, approved, exported, draft_created, exported`.

Mistakes made while building this phase (recorded, not hidden):
- A test expected export error `not_approved` where the designed and correct code is `stale` (v1 approved, v2 pending). The test
  was wrong, the code was right; the test was fixed.
- `test_db` asserted exactly one migration; updated to the two migration files and the new table list.

Known limits (not fixed, by design): expiry uses the server clock (clock skew between replicas is out of scope for single-node
SQLite); an approved version's content hash is stored but exports are not signed.

## Live run of mention-bearing answers (started 2026-12-10)

Change made first: `skip_model_when_absent` (default true). When text rules find no literal mention, `absent` is exact, so
the model is skipped and the result is flagged `absent_decided_by_rules_no_model_call` + `competitors_lexicon_only`.
Trade-off: competitors for those answers come from a small lexicon only (the model found real names such as HubSpot AEO,
Quattr, Topify on an unbranded answer where the lexicon finds only Ahrefs). Also: `AnalysisConfig.from_dict` so restart/retry
rebuild the same config hash (a latent bug found while adding the flag); defaults raised to timeout 420 s, 500 output tokens.
Tests: 112 passed (3 new: no model call for absent, mention still goes to model, flag is part of config identity and survives a
stored-config roundtrip; 2 API tests updated because mention-free answers no longer need a model).

Run: `scripts/run_live_analysis.py`, resumable, records every output to `replay/recordings.jsonl`. About 72 model calls at roughly
105-200 s each. Results appended below when it finishes.
