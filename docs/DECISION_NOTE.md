# Decision note: Kasparro AI visibility analysis

Snapshot: one captured answer per prompt and engine (31 July 2026, India/English). It is not a ranking and not a forecast.

**Scoring and aggregation.** `scoring_v1`, 0-100 per answer: mention 25, recommendation 35, position 15, no negative framing 15,
own-domain citation 10. A component that cannot be observed (position without a verified numbered list; sentiment when the brand is
absent) is excluded and the score is rescaled; `coverage` is stored beside every score. A failed analysis has no score, never zero.
Aggregates always show denominators and are split by *branded* prompts (name Kasparro, so inclusion is expected) and *unbranded*
ones, then by hand-assigned intent (`category_v1`, 6 classes; cells under 5 answers are flagged). Result: 150/150 analysed; Kasparro is
named in 0/75 unbranded and 72/75 branded answers; model labels say recommended 27/75, negative 12/75 (both with the error rates below).

**Backend and review/reliability.** A model proposes labels; deterministic code decides presence (text rules), verifies every
quote, drops unsupported claims and computes scores. SQLite with WAL, short transactions, and slow model calls outside any lock; a
lease-based job queue resumes after a crash; results are unique per (dataset, response, config). Reports are immutable versions
(enforced by SQL triggers, not only code). Roles come from server configuration. Edits use If-Match (stale edit: 412, first writer wins).
A decision names one version and is a single conditional update, so repeated or concurrent decisions cannot both win. A pending review
expires and is never auto-approved; an approval expires too; export needs an approved, unexpired, non-stale version. Diagnostic claims
and quotes are re-checked against stored results on every edit and at submit.

**Alternatives rejected.** Letting the model decide presence (it contradicted the text in 2 of 72 first-run answers, both caught).
An LLM judging the LLM's prose (circular; the grader uses hand labels and arithmetic only). Postgres/queue infrastructure (a single
node does not need it; the single-process assumption is stated). Auto-merging concurrent edits or approving on timeout (silent
wrong outcomes). A hosted model (no authorised access; the adapter slot exists but is not wired).

**Top remedy (R1, investigation first).** Kasparro is absent from all 75 unbranded discovery answers, and these data cannot say why.
First tabulate the cited sources of those answers and check whether any list Kasparro, then decide actions; validate by re-capturing the
25 prompts on 3 engines at least 3 times (baseline 0/75). No ranking gain is promised. R2: disambiguate from Kaspr (11/75 branded answers
name a look-alike). R3: investigate which public claims Kasparro can substantiate, since the doubt in answers is about missing evidence.

**One failure, diagnosis, fix, regression.** In the full live run the 7B model labelled two answers "absent" although the prose names
Kasparro (one said "no data available for a competitor named Kasparro"), and one answer failed because a single evidence quote exceeded
500 characters. Diagnosis: the definition was in the prompt; the model misapplied it, and the strict parser discarded a valid label over a
formatting fault. Fix (`verify_v2`): one corrective re-ask that quotes the proof (still wrong, then a visible failure) and dropping
only the over-long quote. Regression: 10 tests with scripted providers and synthetic text of the same shape; on the real model both
contradictions were repaired on a live re-run and all three responses now succeed. The first-run numbers (3 failures in 72 model calls) are
kept in `docs/VERIFICATION.md`, not overwritten.

**Largest risk.** Acting on the model's *recommended* label: on 29 hand-labelled cases its precision was 17% (it treats favourable
descriptions as recommendations) and an injected instruction inside an answer fooled it (case `e03`). Negative-framing recall was 75%.
The labels are from one labeller and the sets are small and purposive. Repeatability was good on 5 cases run twice live (identical labels, negatives and competitors) but not guaranteed: one earlier case produced a different output on re-run.

**Omissions and unfinished.** No hosted-model adapter; no dashboard; citation sources and Kasparro's own claims were not inspected
(unverified); intents and gold labels have one labeller; replay recordings are not shared; the draft report has not been through human
review; `docs/TIMELOG.md` active time must be entered by the candidate (the tool cannot measure it); full live re-analysis under
`verify_v2` was not run (about 1.7 hours of CPU), so the full-dataset numbers replay the first live run's recorded outputs plus 6 more live calls (2 corrective re-asks, 2 answers the interrupted run never reached, 2 edge cases).

**Questions before release.** Is Kaspr ever an alias of Kasparro (it changes D2 completely)? What evidence standard should "recommended"
meet? Who is the named reviewer and what review deadline applies? Is a fresh capture allowed, since one snapshot cannot show persistence?

**Exactly-once limits.** The database prevents duplicate *results* per (response, config) and duplicate imports, but not duplicate
*model execution*: a crash after a model call returns and before its result commits re-runs that call on resume, and a lease expiry can
run one twice. With a local model that costs time only; with a hosted model it would be billed twice and there is no provider-side
idempotency key. Mitigations: bounded retries and calls, recorded outputs reused by request hash, and a stored trace of every call.

**AI assistance.** Claude Code (Sonnet 5.5) wrote the code, tests, hand labels, diagnostics and this note under the candidate's
direction. Verified by 180+ software tests, mutation checks (removing a guard made 7 tests fail; changing score weights broke 9 of 12
hand-calculated cases), real-HTTP and real-model runs, and gold-label integrity checks. The hand labels and findings still need the
candidate's own review before anything is presented as a human judgement.
