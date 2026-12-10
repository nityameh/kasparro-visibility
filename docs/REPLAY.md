# Replay recordings

**What it is.** `replay/recordings.jsonl` holds the exact JSON a real model (qwen2.5:7b via Ollama) returned for
each answer it analysed. One line per call: `key`, `text` (the model's raw output), `model`, `recorded_mode`
(`live_local`) and the original `latency_ms`. `LLM_MODE=replay` serves those lines back instead of calling a model.

**Why.** It lets a reviewer run the whole workflow (analyse, review, export, evaluation) without Ollama, a GPU, or
an API key, and get the same results every time.

**How a recording is found.** `key = sha256(PROMPT_VERSION + "\n" + answer_text)`. Change the prompt version or the
answer text and the key changes, so a stale recording can never be served for a different input. A request with no
recording FAILS visibly ("no recording for request key ...", non-retryable). It is never answered with an invented result.

**What replay proves and does not prove.** Mechanics only: the pipeline, verifier, scoring, storage, API and review flow
behave the same on real model output. It does NOT measure model quality, variability, latency or cost: those need live runs.
Every replay result is labelled `execution_mode=replay` and the status note says quality is unverified.

**Coverage.** Only answers that name Kasparro in prose call the model (`SKIP_MODEL_WHEN_ABSENT=true`), so only those
need recordings. The other answers are decided by text rules and flagged `absent_decided_by_rules_no_model_call`.

**Creating / refreshing.** `scripts/run_live_analysis.py` appends a recording for every successful live call.
Existing keys are not overwritten.

**Git policy (open decision).** Recordings contain short verbatim quotes from the supplied answers, so `replay/` is
git-ignored for now. The repo is private, which the assignment allows; if you decide to commit them, do it only to a
private repo and review the file first. Never to a public one.
