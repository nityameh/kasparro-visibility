"""Render the comparison as readable markdown (numbers only come from harness.grade)."""
from __future__ import annotations

from . import metrics as M


def _f(x, pct=True) -> str:
    if x is None:
        return "n/a"
    return f"{x * 100:.0f}%" if pct else f"{x:.2f}"


def _class_table(m: dict) -> list[str]:
    lines = ["| label | support | precision | recall | F1 |", "|---|---|---|---|---|"]
    for c in M.STATUSES:
        p = m["status"]["per_class"][c]
        lines.append(f"| status = {c} | {p['support']} | {_f(p['precision'])} | {_f(p['recall'])} | {_f(p['f1'])} |")
    for name, key in (("negative", "negative"), ("own-domain cited", "own_domain_cited"), ("look-alike named", "lookalike_named"),
                      ("competitors (micro)", "competitors")):
        p = m[key]
        lines.append(f"| {name} | {p['support']} | {_f(p['precision'])} | {_f(p['recall'])} | {_f(p['f1'])} |")
    return lines


def render(meta: dict, run_info: dict, results: dict, score_check: dict, stored_check: dict | None,
           integrity: list[str], variability: dict | None) -> str:
    L = ["# Evaluation report", "",
         f"Generated: {run_info['generated_at']}  |  gold: `{meta.get('gold_version', 'gold_v1')}`  |  "
         f"scoring: `{score_check['scoring_version']}`", "",
         "**How to read this.** Gold labels were written by one labeller before any tuning (see `eval/gold_v1.jsonl` meta). "
         "Selection was purposive, not random, and the sets are small, so a percentage is a description of these cases, "
         "not an estimate of accuracy on all 150 answers. Cells with support below 5 are indicative only.", ""]
    L += ["## Execution modes (every number below is labelled with how it was produced)", ""]
    for name, s in run_info["systems"].items():
        L.append(f"- **{name}**: mode `{s['execution_mode']}`, model `{s['model']}`. {s['quality_note']}")
    L += ["", "## Gold integrity", ""]
    L += [f"- {p}" for p in integrity] or ["- every evidence excerpt was found in its source text; label/evidence rules satisfied."]
    L += ["", "## Deterministic score arithmetic (separate from model quality)", "",
          f"- hand-calculated table: {score_check['cases']} cases, mismatches: {len(score_check['mismatches'])} "
          f"-> {'PASS' if score_check['ok'] else 'FAIL ' + str(score_check['mismatches'])}"]
    if stored_check:
        L.append(f"- stored results re-derived from their stored components: {stored_check['checked']} checked, "
                 f"mismatches: {len(stored_check['mismatches'])} -> {'PASS' if stored_check['ok'] else 'FAIL'}")
    for split in ("tune", "final", "edge", "all"):
        L += ["", f"## Split: {split}", ""]
        for name, res in results.items():
            r = res.get(split)
            if not r:
                continue
            L += [f"### {name}", "",
                  f"eligible {r['eligible']} | successful {r['successful']} | failed {r['failed']} | skipped {r['skipped']}"
                  f" | model latency mean {r['latency_ms']['mean']} ms over {r['latency_ms']['calls']} calls", ""]
            for view, title in (("end_to_end", "end-to-end (failures count as misses)"), ("successful_only", "successful analyses only")):
                if r[view] is None or (view == "successful_only" and not (r["failed"] or r["skipped"])):
                    continue
                m = r[view]
                if view == "end_to_end" and not (r["failed"] or r["skipped"]):
                    title = "all cases succeeded, so end-to-end and successful-only views are identical"
                L += [f"**{title}** - status accuracy {_f(m['status']['accuracy'])} on {m['status']['n']} cases", ""] + _class_table(m) + [""]
                if view == "end_to_end":
                    L += ["confusion (rows = gold, columns = predicted):", "", "| gold \\ pred | absent | mentioned | recommended | FAILED |", "|---|---|---|---|---|"]
                    for g, row in m["status"]["confusion"].items():
                        L.append(f"| {g} | {row['absent']} | {row['mentioned']} | {row['recommended']} | {row['FAILED']} |")
                    L.append("")
            if r["failures"]:
                L += ["failures (visible, not hidden):", ""] + [f"- `{x['case_id']}`: {x['reason']}" for x in r["failures"]] + [""]
            if r["disagreements"]:
                L += ["disagreements with gold (status or negative):", ""]
                L += [f"- `{d['case_id']}`{' (gold marked ambiguous)' if d['ambiguous'] else ''}: status gold {d['gold']} vs {d['pred']}; "
                      f"negative gold {d['gold_negative']} vs {d['pred_negative']}" for d in r["disagreements"]] + [""]
    if variability:
        L += ["", "## Live repeatability (same cases run twice)", "", variability.get("summary", "")]
    L += ["", "## Limits of this grader", "",
          "- One labeller, no inter-rater agreement; 'ambiguous' cases are flagged but still counted.",
          "- Small, purposively chosen sets: no confidence intervals are claimed.",
          "- Exact-match status/negative grading cannot tell a reasonable disagreement from a model error; read the disagreement list.",
          "- Competitor matching is name-based (case/punctuation-insensitive, substring tolerant); the gold list is what the labeller noticed.",
          "- Evidence excerpts are checked for existence in the source, not for whether they truly support the label: that is human review.",
          "- The grader never uses a model to judge a model's prose."]
    return "\n".join(L) + "\n"
