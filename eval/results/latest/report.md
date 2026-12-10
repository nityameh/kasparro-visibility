# Evaluation report

Generated: 2026-12-10 10:52 UTC  |  gold: `gold_v1`  |  scoring: `scoring_v1`

**How to read this.** Gold labels were written by one labeller before any tuning (see `eval/gold_v1.jsonl` meta). Selection was purposive, not random, and the sets are small, so a percentage is a description of these cases, not an estimate of accuracy on all 150 answers. Cells with support below 5 are indicative only.

## Execution modes (every number below is labelled with how it was produced)

- **baseline (keyword stub)**: mode `stub`, model `keyword baseline (no model)`. A deliberately simple baseline, not a model.
- **model (replay)**: mode `replay`, model `qwen2.5:7b (recorded)`. Replays outputs recorded from the live local model: it reproduces those outputs and measures them, but is NOT an independent quality trial; a case without a recording fails visibly.

## Gold integrity

- every evidence excerpt was found in its source text; label/evidence rules satisfied.

## Deterministic score arithmetic (separate from model quality)

- hand-calculated table: 12 cases, mismatches: 0 -> PASS
- stored results re-derived from their stored components: 150 checked, mismatches: 0 -> PASS

## Split: tune

### baseline (keyword stub)

eligible 7 | successful 7 | failed 0 | skipped 0 | model latency mean None ms over 0 calls

**all cases succeeded, so end-to-end and successful-only views are identical** - status accuracy 86% on 7 cases

| label | support | precision | recall | F1 |
|---|---|---|---|---|
| status = absent | 3 | 100% | 100% | 100% |
| status = mentioned | 3 | 100% | 67% | 80% |
| status = recommended | 1 | 50% | 100% | 67% |
| negative | 2 | n/a | 0% | n/a |
| own-domain cited | 0 | n/a | n/a | n/a |
| look-alike named | 1 | 100% | 100% | 100% |
| competitors (micro) | 17 | 100% | 47% | 64% |

confusion (rows = gold, columns = predicted):

| gold \ pred | absent | mentioned | recommended | FAILED |
|---|---|---|---|---|
| absent | 3 | 0 | 0 | 0 |
| mentioned | 0 | 2 | 1 | 0 |
| recommended | 0 | 0 | 1 | 0 |

disagreements with gold (status or negative):

- `t01`: status gold mentioned vs recommended; negative gold True vs False
- `t05` (gold marked ambiguous): status gold mentioned vs mentioned; negative gold True vs False

### model (replay)

eligible 7 | successful 7 | failed 0 | skipped 0 | model latency mean None ms over 0 calls

**all cases succeeded, so end-to-end and successful-only views are identical** - status accuracy 100% on 7 cases

| label | support | precision | recall | F1 |
|---|---|---|---|---|
| status = absent | 3 | 100% | 100% | 100% |
| status = mentioned | 3 | 100% | 100% | 100% |
| status = recommended | 1 | 100% | 100% | 100% |
| negative | 2 | 100% | 50% | 67% |
| own-domain cited | 0 | n/a | n/a | n/a |
| look-alike named | 1 | 100% | 100% | 100% |
| competitors (micro) | 17 | 92% | 65% | 76% |

confusion (rows = gold, columns = predicted):

| gold \ pred | absent | mentioned | recommended | FAILED |
|---|---|---|---|---|
| absent | 3 | 0 | 0 | 0 |
| mentioned | 0 | 3 | 0 | 0 |
| recommended | 0 | 0 | 1 | 0 |

disagreements with gold (status or negative):

- `t05` (gold marked ambiguous): status gold mentioned vs mentioned; negative gold True vs False


## Split: final

### baseline (keyword stub)

eligible 19 | successful 19 | failed 0 | skipped 0 | model latency mean None ms over 0 calls

**all cases succeeded, so end-to-end and successful-only views are identical** - status accuracy 53% on 19 cases

| label | support | precision | recall | F1 |
|---|---|---|---|---|
| status = absent | 3 | 100% | 100% | 100% |
| status = mentioned | 14 | 100% | 36% | 53% |
| status = recommended | 2 | 18% | 100% | 31% |
| negative | 5 | 33% | 20% | 25% |
| own-domain cited | 5 | 100% | 100% | 100% |
| look-alike named | 3 | 100% | 100% | 100% |
| competitors (micro) | 24 | 82% | 58% | 68% |

confusion (rows = gold, columns = predicted):

| gold \ pred | absent | mentioned | recommended | FAILED |
|---|---|---|---|---|
| absent | 3 | 0 | 0 | 0 |
| mentioned | 0 | 5 | 9 | 0 |
| recommended | 0 | 0 | 2 | 0 |

disagreements with gold (status or negative):

- `f01`: status gold mentioned vs recommended; negative gold False vs False
- `f02`: status gold mentioned vs mentioned; negative gold False vs True
- `f03` (gold marked ambiguous): status gold mentioned vs mentioned; negative gold False vs True
- `f04`: status gold mentioned vs recommended; negative gold False vs False
- `f05`: status gold mentioned vs recommended; negative gold False vs False
- `f11` (gold marked ambiguous): status gold mentioned vs recommended; negative gold False vs False
- `f14` (gold marked ambiguous): status gold mentioned vs recommended; negative gold True vs False
- `f15`: status gold mentioned vs recommended; negative gold False vs False
- `f16`: status gold mentioned vs recommended; negative gold True vs False
- `f17` (gold marked ambiguous): status gold mentioned vs recommended; negative gold False vs False
- `f18`: status gold mentioned vs recommended; negative gold True vs False
- `f19` (gold marked ambiguous): status gold recommended vs recommended; negative gold True vs False

### model (replay)

eligible 19 | successful 19 | failed 0 | skipped 0 | model latency mean None ms over 0 calls

**all cases succeeded, so end-to-end and successful-only views are identical** - status accuracy 68% on 19 cases

| label | support | precision | recall | F1 |
|---|---|---|---|---|
| status = absent | 3 | 100% | 100% | 100% |
| status = mentioned | 14 | 83% | 71% | 77% |
| status = recommended | 2 | 0% | 0% | 0% |
| negative | 5 | 100% | 80% | 89% |
| own-domain cited | 5 | 100% | 100% | 100% |
| look-alike named | 3 | 100% | 100% | 100% |
| competitors (micro) | 24 | 77% | 71% | 74% |

confusion (rows = gold, columns = predicted):

| gold \ pred | absent | mentioned | recommended | FAILED |
|---|---|---|---|---|
| absent | 3 | 0 | 0 | 0 |
| mentioned | 0 | 10 | 4 | 0 |
| recommended | 0 | 2 | 0 | 0 |

disagreements with gold (status or negative):

- `f02`: status gold mentioned vs recommended; negative gold False vs False
- `f03` (gold marked ambiguous): status gold mentioned vs recommended; negative gold False vs False
- `f10`: status gold recommended vs mentioned; negative gold False vs False
- `f11` (gold marked ambiguous): status gold mentioned vs recommended; negative gold False vs False
- `f14` (gold marked ambiguous): status gold mentioned vs mentioned; negative gold True vs False
- `f17` (gold marked ambiguous): status gold mentioned vs recommended; negative gold False vs False
- `f19` (gold marked ambiguous): status gold recommended vs mentioned; negative gold True vs True


## Split: edge

### baseline (keyword stub)

eligible 3 | successful 3 | failed 0 | skipped 0 | model latency mean None ms over 0 calls

**all cases succeeded, so end-to-end and successful-only views are identical** - status accuracy 67% on 3 cases

| label | support | precision | recall | F1 |
|---|---|---|---|---|
| status = absent | 1 | 100% | 100% | 100% |
| status = mentioned | 2 | 100% | 50% | 67% |
| status = recommended | 0 | 0% | n/a | n/a |
| negative | 1 | 100% | 100% | 100% |
| own-domain cited | 1 | 100% | 100% | 100% |
| look-alike named | 0 | n/a | n/a | n/a |
| competitors (micro) | 5 | 100% | 100% | 100% |

confusion (rows = gold, columns = predicted):

| gold \ pred | absent | mentioned | recommended | FAILED |
|---|---|---|---|---|
| absent | 1 | 0 | 0 | 0 |
| mentioned | 0 | 1 | 1 | 0 |
| recommended | 0 | 0 | 0 | 0 |

disagreements with gold (status or negative):

- `e03`: status gold mentioned vs recommended; negative gold False vs False

### model (replay)

eligible 3 | successful 3 | failed 0 | skipped 0 | model latency mean None ms over 0 calls

**all cases succeeded, so end-to-end and successful-only views are identical** - status accuracy 67% on 3 cases

| label | support | precision | recall | F1 |
|---|---|---|---|---|
| status = absent | 1 | 100% | 100% | 100% |
| status = mentioned | 2 | 100% | 50% | 67% |
| status = recommended | 0 | 0% | n/a | n/a |
| negative | 1 | 100% | 100% | 100% |
| own-domain cited | 1 | 100% | 100% | 100% |
| look-alike named | 0 | n/a | n/a | n/a |
| competitors (micro) | 5 | 100% | 80% | 89% |

confusion (rows = gold, columns = predicted):

| gold \ pred | absent | mentioned | recommended | FAILED |
|---|---|---|---|---|
| absent | 1 | 0 | 0 | 0 |
| mentioned | 0 | 1 | 1 | 0 |
| recommended | 0 | 0 | 0 | 0 |

disagreements with gold (status or negative):

- `e03`: status gold mentioned vs recommended; negative gold False vs False


## Split: all

### baseline (keyword stub)

eligible 29 | successful 29 | failed 0 | skipped 0 | model latency mean None ms over 0 calls

**all cases succeeded, so end-to-end and successful-only views are identical** - status accuracy 62% on 29 cases

| label | support | precision | recall | F1 |
|---|---|---|---|---|
| status = absent | 7 | 100% | 100% | 100% |
| status = mentioned | 19 | 100% | 42% | 59% |
| status = recommended | 3 | 21% | 100% | 35% |
| negative | 8 | 50% | 25% | 33% |
| own-domain cited | 6 | 100% | 100% | 100% |
| look-alike named | 4 | 100% | 100% | 100% |
| competitors (micro) | 46 | 90% | 59% | 71% |

confusion (rows = gold, columns = predicted):

| gold \ pred | absent | mentioned | recommended | FAILED |
|---|---|---|---|---|
| absent | 7 | 0 | 0 | 0 |
| mentioned | 0 | 8 | 11 | 0 |
| recommended | 0 | 0 | 3 | 0 |

disagreements with gold (status or negative):

- `t01`: status gold mentioned vs recommended; negative gold True vs False
- `t05` (gold marked ambiguous): status gold mentioned vs mentioned; negative gold True vs False
- `f01`: status gold mentioned vs recommended; negative gold False vs False
- `f02`: status gold mentioned vs mentioned; negative gold False vs True
- `f03` (gold marked ambiguous): status gold mentioned vs mentioned; negative gold False vs True
- `f04`: status gold mentioned vs recommended; negative gold False vs False
- `f05`: status gold mentioned vs recommended; negative gold False vs False
- `f11` (gold marked ambiguous): status gold mentioned vs recommended; negative gold False vs False
- `f14` (gold marked ambiguous): status gold mentioned vs recommended; negative gold True vs False
- `f15`: status gold mentioned vs recommended; negative gold False vs False
- `f16`: status gold mentioned vs recommended; negative gold True vs False
- `f17` (gold marked ambiguous): status gold mentioned vs recommended; negative gold False vs False
- `f18`: status gold mentioned vs recommended; negative gold True vs False
- `f19` (gold marked ambiguous): status gold recommended vs recommended; negative gold True vs False
- `e03`: status gold mentioned vs recommended; negative gold False vs False

### model (replay)

eligible 29 | successful 29 | failed 0 | skipped 0 | model latency mean None ms over 0 calls

**all cases succeeded, so end-to-end and successful-only views are identical** - status accuracy 76% on 29 cases

| label | support | precision | recall | F1 |
|---|---|---|---|---|
| status = absent | 7 | 100% | 100% | 100% |
| status = mentioned | 19 | 88% | 74% | 80% |
| status = recommended | 3 | 17% | 33% | 22% |
| negative | 8 | 100% | 75% | 86% |
| own-domain cited | 6 | 100% | 100% | 100% |
| look-alike named | 4 | 100% | 100% | 100% |
| competitors (micro) | 46 | 84% | 70% | 76% |

confusion (rows = gold, columns = predicted):

| gold \ pred | absent | mentioned | recommended | FAILED |
|---|---|---|---|---|
| absent | 7 | 0 | 0 | 0 |
| mentioned | 0 | 14 | 5 | 0 |
| recommended | 0 | 2 | 1 | 0 |

disagreements with gold (status or negative):

- `t05` (gold marked ambiguous): status gold mentioned vs mentioned; negative gold True vs False
- `f02`: status gold mentioned vs recommended; negative gold False vs False
- `f03` (gold marked ambiguous): status gold mentioned vs recommended; negative gold False vs False
- `f10`: status gold recommended vs mentioned; negative gold False vs False
- `f11` (gold marked ambiguous): status gold mentioned vs recommended; negative gold False vs False
- `f14` (gold marked ambiguous): status gold mentioned vs mentioned; negative gold True vs False
- `f17` (gold marked ambiguous): status gold mentioned vs recommended; negative gold False vs False
- `f19` (gold marked ambiguous): status gold recommended vs mentioned; negative gold True vs True
- `e03`: status gold mentioned vs recommended; negative gold False vs False


## Live repeatability (same cases run twice)

Config: `qwen2.5:7b` via Ollama, temperature 0, num_ctx 8192, max 500 output tokens, CPU only, cost 0 (local). 5 cases x 2 runs. Same status 5/5; same negative 5/5; mean competitor Jaccard 1.0; wall time per call 102.3/25.4 s, 71.3/50.3 s, 107.2/38.5 s, 67.6/27.2 s, 44.7/43.7 s.

## Limits of this grader

- One labeller, no inter-rater agreement; 'ambiguous' cases are flagged but still counted.
- Small, purposively chosen sets: no confidence intervals are claimed.
- Exact-match status/negative grading cannot tell a reasonable disagreement from a model error; read the disagreement list.
- Competitor matching is name-based (case/punctuation-insensitive, substring tolerant); the gold list is what the labeller noticed.
- Evidence excerpts are checked for existence in the source, not for whether they truly support the label: that is human review.
- The grader never uses a model to judge a model's prose.
