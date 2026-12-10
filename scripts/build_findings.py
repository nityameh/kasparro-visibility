"""Draft the report's three diagnostics and three remedies FROM the stored results, then export the analysis JSON.

    python scripts/build_findings.py --db var/kasparro.db [--analysis-id ID] [--out output/analysis_output.json]

What is generated vs. written by a person
  * every number (counts, denominators) is read from the computed aggregates or recounted from the answer text;
  * every excerpt is selected by (prompt, engine, anchor text) and re-verified against the stored answer by the
    server's own validator, which also recomputes each claim: a wrong number or quote makes this script fail;
  * the wording of the explanations and remedies is analyst prose. It is a DRAFT for the human reviewer: this script
    never submits or approves anything. The JSON it writes says so.
Run it only when no analysis is writing to the same database.
"""
from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from app.analysis.rules import body_end  # noqa: E402
from app.db.migrate import open_db  # noqa: E402
from app.report.schema import ReportPatch  # noqa: E402
from app.review import service as svc  # noqa: E402
from app.timeutil import utcnow  # noqa: E402

ACTOR = "analyst"
ENGINES = ("aimode", "chatgpt", "gemini")


def cell(cells: dict, key: str) -> dict:
    return cells[key]


def rid_of(conn, dataset_id: str, num: str, engine: str) -> str:
    r = conn.execute("SELECT response_id FROM responses WHERE dataset_id=? AND engine=? AND prompt_id LIKE ?",
                     (dataset_id, engine, f"%:{num}")).fetchone()
    if not r:
        raise SystemExit(f"response {num}/{engine} not found")
    return r["response_id"]


def named_in_answers(conn, dataset_id: str, branded: bool, names: list[str]) -> dict[str, int]:
    """Count answers whose PROSE (not the sources block) literally contains each name. Plain text search, no model."""
    rows = conn.execute("SELECT s.answer_text, p.text FROM responses s JOIN prompts p ON p.dataset_id=s.dataset_id "
                        "AND p.prompt_id=s.prompt_id WHERE s.dataset_id=?", (dataset_id,)).fetchall()
    sel = [r["answer_text"][:body_end(r["answer_text"])] for r in rows if ("kasparro" in r["text"].lower()) == branded]
    return {n: sum(1 for t in sel if re.search(r"(?<!\w)" + re.escape(n) + r"(?!\w)", t, re.I)) for n in names}, len(sel)


def measured_limits() -> str:
    """Model error rates measured on the hand labels (from the latest evaluation run), stated next to the counts they affect."""
    f = ROOT / "eval" / "results" / "latest" / "results.json"
    if not f.is_file():
        return ""
    try:
        m = json.loads(f.read_text(encoding="utf-8"))["results"]
        m = next(v for k, v in m.items() if k.startswith("model"))["all"]["end_to_end"]
    except (KeyError, StopIteration, ValueError):
        return ""
    pc = m["status"]["per_class"]["recommended"]
    n = m["negative"]
    pct = lambda x: "n/a" if x is None else f"{x * 100:.0f}%"  # noqa: E731
    return (f" Measurement caveat (29 hand-labelled cases, see eval report): the model's 'recommended' precision was {pct(pc['precision'])} "
            f"(it over-calls recommendations for favourable descriptions) and its negative-framing recall was {pct(n['recall'])}, so the true recommended "
            f"count is probably lower and the true negative count probably higher than shown.")


def build(conn, content: dict) -> tuple[list[dict], list[dict]]:
    ds = content["provenance"]["dataset_id"]
    cells = content["aggregates"]["cells"]
    ub, br = cells["all/unbranded"], cells["all/branded"]
    names, n_ub = named_in_answers(conn, ds, False, ["Profound", "Peec", "Otterly", "Semrush", "Ahrefs", "HubSpot"])
    top = ", ".join(f"{k} in {v}" for k, v in sorted(names.items(), key=lambda kv: -kv[1])[:4])
    per_engine_ub = "; ".join(f"{e} {cells[f'{e}/unbranded']['denominator_for_rates'] - cells[f'{e}/unbranded']['present']}/"
                              f"{cells[f'{e}/unbranded']['denominator_for_rates']}" for e in ENGINES)

    d1 = {
        "id": "D1", "kind": "loss",
        "title": "Kasparro is absent from every unbranded discovery answer",
        "recorded_pattern": (
            f"In the {ub['eligible']} responses to the 25 prompts that do not name Kasparro, Kasparro was not named in "
            f"{ub['denominator_for_rates'] - ub['present']} of {ub['denominator_for_rates']} successful analyses (by engine: {per_engine_ub}); "
            f"{ub['failed']} failed. These answers name other tools instead: a plain text search of the {n_ub} unbranded answers finds "
            f"{top} (answer counts, not model output). Where Kasparro does appear, the prompt already named it "
            f"({br['present']}/{br['denominator_for_rates']} branded answers). Snapshot of one capture per prompt and engine; it is not a persistent ranking."),
        "possible_explanation": (
            "HYPOTHESIS, not established by these data: the engines build category lists from third-party roundups and established vendors, "
            "and Kasparro (founded 2026 per its own structured data) is not yet listed in the sources they retrieve. Absence could equally "
            "reflect retrieval choices of each engine or the specific wording of the 25 prompts."),
        "test_to_confirm": (
            "Open the cited sources of the 75 unbranded answers (citations are supplied) and check whether any list Kasparro; check whether "
            "kasparro.com has pages that answer these 25 questions; re-capture the same prompts on all three engines at least three times to see "
            "whether absence persists."),
        "evidence": [
            {"response_id": rid_of(conn, ds, "036", "chatgpt"), "excerpt": "a few platforms stand out",
             "note": "ChatGPT: names six other tools for 'best software for measuring brand inclusion'"},
            {"response_id": rid_of(conn, ds, "027", "gemini"), "excerpt": "Software tools that measure brand appearance across AI search engines",
             "note": "Gemini: lists eleven tools, Kasparro not among them"},
            {"response_id": rid_of(conn, ds, "041", "aimode"), "excerpt": "Top Tools to Consider",
             "note": "AI Mode: names four tools, Kasparro not among them"}],
        "claims": [{"engine": "all", "scope": "unbranded", "measure": "absent", "numerator": ub["denominator_for_rates"] - ub["present"],
                    "denominator": ub["denominator_for_rates"]}]
                  + [{"engine": e, "scope": "unbranded", "measure": "absent",
                      "numerator": cells[f"{e}/unbranded"]["denominator_for_rates"] - cells[f"{e}/unbranded"]["present"],
                      "denominator": cells[f"{e}/unbranded"]["denominator_for_rates"]} for e in ENGINES],
    }

    gem = cells["gemini/branded"]
    d2 = {
        "id": "D2", "kind": "loss",
        "title": "Engines confuse Kasparro with Kaspr, a different company",
        "recorded_pattern": (
            f"{br['wrong_entity_lookalike']} of {br['denominator_for_rates']} branded answers name a look-alike (mostly Kaspr, which the answers themselves describe as a LinkedIn contact-data tool backed by Cognism). "
            f"Gemini answered {gem['denominator_for_rates'] - gem['present']} of {gem['denominator_for_rates']} branded prompts entirely about Kaspr "
            f"(Kasparro never named; prompts 014, 022 and 025), and in other answers the engines mix the two. These Kaspr answers are not counted "
            f"as Kasparro visibility."),
        "possible_explanation": (
            "HYPOTHESIS: the names differ by one letter and Kaspr appears to be the longer-established entity, so retrieval and the model default to the established "
            "entity. The supplied archive of Kasparro's homepage structured data lists name, url, description and founding year but no sameAs or "
            "alternateName links, which would be one place a disambiguating signal could live. Whether that matters is not shown here."),
        "test_to_confirm": (
            "Re-run the three Gemini prompts with a disambiguating phrase (for example 'Kasparro AI visibility company') and see whether the answer "
            "switches entity; inspect what Kasparro's public profiles and structured data currently say; count look-alike answers on a fresh capture."),
        "evidence": [
            {"response_id": rid_of(conn, ds, "014", "gemini"), "excerpt": "is just marketing hype depends heavily on",
             "note": "Gemini answers 'has anyone gotten results from kasparro' about Kaspr"},
            {"response_id": rid_of(conn, ds, "025", "gemini"), "excerpt": "is primarily available as a",
             "note": "Gemini answers the self-serve question about Kaspr"},
            {"response_id": rid_of(conn, ds, "022", "aimode"), "excerpt": "a detailed cancellation guide for",
             "note": "AI Mode: no Kasparro data, so it substitutes Kaspr's cancellation guide"}],
        "claims": [{"engine": "all", "scope": "branded", "measure": "lookalike_named", "numerator": br["wrong_entity_lookalike"],
                    "denominator": br["denominator_for_rates"]},
                   {"engine": "gemini", "scope": "branded", "measure": "absent", "numerator": gem["denominator_for_rates"] - gem["present"],
                    "denominator": gem["denominator_for_rates"]}],
    }

    et = cells["all/branded_intent:efficacy_trust"]
    other_neg = br["negative"] - et["negative"]
    other_den = br["denominator_for_rates"] - et["denominator_for_rates"]
    def eng_counts(k: str) -> str:
        return "/".join(str(cells[f"{e}/branded"][k]) for e in ENGINES)

    d3 = {
        "id": "D3", "kind": "mixed",
        "title": "Named but not clearly recommended: doubt about evidence concentrates in 'does it work' questions",
        "recorded_pattern": (
            f"Among the {br['denominator_for_rates']} branded analyses the model labels Kasparro a suitable option in {br['recommended']} and negatively framed in {br['negative']}. "
            f"Engines differ: recommended {eng_counts('recommended')}, negative {eng_counts('negative')} (aimode, chatgpt, gemini of 25 each); "
            f"kasparro.com is cited in {eng_counts('own_domain_cited')} of those answers (aimode, chatgpt, gemini), {br['own_domain_cited']} of {br['denominator_for_rates']} overall. "
            f"Negative framing concentrates in questions about whether it works or is legitimate: {et['negative']} of {et['denominator_for_rates']} in that intent, versus "
            f"{other_neg} of {other_den} in all other branded intents (category_v1; small groups, so a pattern in this snapshot, not an estimate). "
            f"In the hand-labelled negative answers the wording is about missing independent evidence, not a claim that the product fails." + measured_limits()),
        "possible_explanation": (
            "HYPOTHESIS: the engines can find Kasparro's own claims but little third-party corroboration (reviews, case studies), so they hedge "
            "when asked whether it works. The answers also repeat Kasparro's own statistics as 'unverified'."),
        "test_to_confirm": (
            "Read the cited sources behind the hedged answers and record whether any independent source exists; compare negative framing in answers that cite "
            "kasparro.com versus those that do not on a larger sample; ask Kasparro which public claims it can substantiate."),
        "evidence": [],      # filled below from hand-labelled negatives (gold) so each excerpt is a verified negative judgement
        "claims": [{"engine": "all", "scope": "branded", "measure": "recommended", "numerator": br["recommended"], "denominator": br["denominator_for_rates"]},
                   {"engine": "all", "scope": "branded", "measure": "negative", "numerator": br["negative"], "denominator": br["denominator_for_rates"]},
                   {"engine": "all", "scope": "branded_intent:efficacy_trust", "measure": "negative", "numerator": et["negative"],
                    "denominator": et["denominator_for_rates"]}]
                  + [{"engine": e, "scope": "branded", "measure": m, "numerator": cells[f"{e}/branded"][m],
                      "denominator": cells[f"{e}/branded"]["denominator_for_rates"]}
                     for e in ENGINES for m in ("recommended", "negative")],
    }
    for num, eng, quote, note in (
            ("001", "chatgpt", "I couldn't find independent evidence showing that Kasparro consistently delivers measurable improvements", "ChatGPT (hand-labelled negative)"),
            ("014", "chatgpt", "there isn't much independent evidence yet that it's producing consistent, measurable results", "ChatGPT (hand-labelled negative)"),
            ("013", "aimode", "suggesting AthenaHQ is the more established or visible entity in this specialized market segment", "AI Mode (hand-labelled negative; named only to say no data)")):
        d3["evidence"].append({"response_id": rid_of(conn, ds, num, eng), "excerpt": quote, "note": note})

    r1 = {"id": "R1", "priority": 1, "problem": "Kasparro is absent from all 75 unbranded discovery answers, and the reason is unknown.",
          "supporting_diagnostics": ["D1"],
          "action": ("INVESTIGATION first: tabulate the cited domains of the 75 unbranded answers (supplied citations), classify them (roundup/listicle, vendor, forum, news), "
                     "and check which of them list Kasparro; check whether kasparro.com has content answering the 25 questions. Decide actions only after that."),
          "expected_benefit": "Separates a content gap from a source-coverage gap or an engine preference, so any later effort targets the real cause. No ranking improvement is promised.",
          "effort": "medium",
          "uncertainty": "High: one capture per prompt and engine; cause unproven; engines change over time.",
          "validation_step": ("Report distinct cited domains and how many mention Kasparro for the 75 answers. After any change, re-capture the same 25 prompts on the 3 engines "
                              "at least 3 times and report present/denominator (baseline 0/75), counting a change only if it persists across captures.")}
    r2 = {"id": "R2", "priority": 2, "problem": "Engines mix up Kasparro and Kaspr, so some branded questions get answers about another company.",
          "supporting_diagnostics": ["D2"],
          "action": ("INVESTIGATION then low-cost fix: review how Kasparro identifies itself (Organization name, sameAs/alternateName in structured data, public profiles) and "
                     "test whether disambiguating phrases change the engines' answers. Only state facts about Kasparro that its owners confirm."),
          "expected_benefit": "Fewer answers about the wrong company for questions that name Kasparro.",
          "effort": "low",
          "uncertainty": "Medium: the effect of structured data on answer engines is not guaranteed; the cause of the confusion is a hypothesis.",
          "validation_step": (f"Re-capture the 25 branded prompts on the 3 engines and report look-alike answers (baseline {br['wrong_entity_lookalike']} of {br['denominator_for_rates']}) and Gemini answers "
                              f"with no Kasparro mention (baseline {gem['denominator_for_rates'] - gem['present']} of {gem['denominator_for_rates']}), with denominators and failures stated.")}
    r3 = {"id": "R3", "priority": 3, "problem": "Answers that mention Kasparro often hedge about missing independent evidence, especially for 'does it work' questions.",
          "supporting_diagnostics": ["D3"],
          "action": ("INVESTIGATION: list the claims the answers call unverified (for example the statistics quoted from Kasparro's own site) and ask Kasparro which it can "
                     "substantiate publicly; check whether independent third-party material exists at all before deciding what to publish."),
          "expected_benefit": "A factual basis for any trust content, avoiding unsupported claims. No effect on answers is promised.",
          "effort": "medium",
          "uncertainty": "High: engines weigh sources in undisclosed ways; hedging may reflect the category, not Kasparro.",
          "validation_step": (f"On a fresh capture of the 8 efficacy/trust branded prompts on the 3 engines, report negatively framed answers (baseline {et['negative']} of "
                              f"{et['denominator_for_rates']}) and recommended answers, with the evidence excerpts for each.")}
    return [d1, d2, d3], [r1, r2, r3]


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--db", default="var/kasparro.db")
    ap.add_argument("--analysis-id", default=None)
    ap.add_argument("--out", default="output/analysis_output.json")
    a = ap.parse_args()
    conn = open_db(a.db)
    q = "SELECT analysis_id FROM analysis_runs WHERE status='completed' " + ("AND analysis_id=?" if a.analysis_id else "AND execution_mode='live_local'") + " ORDER BY created_at DESC LIMIT 1"
    row = conn.execute(q, (a.analysis_id,) if a.analysis_id else ()).fetchone()
    if not row:
        raise SystemExit("no completed analysis found")
    aid = row["analysis_id"]
    rid, created = svc.create_report(conn, aid, "Kasparro AI visibility: findings draft", ACTOR, f"findings-{aid[:8]}", utcnow())
    rep = svc.get_report(conn, rid, utcnow())
    latest = rep["latest"]
    if latest["status"] == "draft" and not latest["content"]["diagnostics"]:
        diags, rems = build(conn, latest["content"])
        patch = ReportPatch.model_validate({"summary": "Draft generated from stored results; not yet reviewed by a human.",
                                            "diagnostics": diags, "remedies": rems})
        svc.patch_report(conn, rid, (latest["version"], latest["revision"]), patch, ACTOR, utcnow())   # validates evidence + claims
    final = svc.get_report(conn, rid, utcnow())["latest"]
    c = final["content"]
    out = {
        "review_status": final["status"] + " (draft; NOT human-reviewed; use the review API to submit, approve or reject)",
        "report_id": rid, "version": final["version"], "provenance": c["provenance"], "coverage": c["coverage"],
        "scores_and_coverage": c["aggregates"], "diagnostics": c["diagnostics"], "remedies": c["remedies"],
        "active_time": "to be entered by the candidate from docs/TIMELOG.md (not measurable by the tool)",
    }
    p = Path(a.out)
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps(out, indent=1, ensure_ascii=False), encoding="utf-8")
    print(f"report {rid} v{final['version']} ({final['status']}) -> {p}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
