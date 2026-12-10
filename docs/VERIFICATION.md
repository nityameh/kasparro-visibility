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

## Step 0 / 1 results

| Check | Command | Result |
|---|---|---|
| Pack integrity (data files) | manual SHA-256 vs `PACK_MANIFEST.json` | 13/13 data/reference/tool files match; 2 brief documents differ (U1) |
| Ollama available | `ollama list` | `qwen2.5:7b` (4.7 GB) + `llama3.2:1b` present |
| Structured output smoke test | `/api/chat` with `format` schema | valid JSON both models; 7B 20.6 s incl. cold load, 1B 8.4 s |
| Health test | `pytest tests/test_health.py` | pass |
| DB schema/migration/transaction tests | `pytest tests/test_db.py` | 16 tests pass (idempotent init, pragmas, FK, enum, failed-result-no-score CHECK, unique result per config, unique analysis per config, rollback, nested-tx refusal, failed migration atomic rollback, bad filename) |
| Full suite after Step 1 | `pytest -q` | **17 passed**, 1 warning (Starlette suggests `httpx2` for TestClient; harmless) |
