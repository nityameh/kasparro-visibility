"""Deterministic report skeleton: provenance, coverage and aggregates from stored results.

No model involved. Every rate states its denominator; failed analyses are counted as failures and are
never folded into a rate as zeros. 'branded' = the PROMPT names Kasparro (inclusion there is expected, so
it must be read separately from unbranded discovery prompts).
Category scheme: category_v1 (branded flag x hand-assigned intent), see categories.py.
"""
from __future__ import annotations

import json
import sqlite3
from collections import defaultdict

from .categories import CATEGORY_VERSION, intent_of, is_branded, load as load_categories

LOW_N = 5      # cells with fewer successful analyses are flagged: indicative only
ENGINES = ("aimode", "chatgpt", "gemini")


def _quality_note(mode: str) -> str:
    if mode == "stub":
        return "keyword baseline, no model: model-quality results are UNVERIFIED (stub mode)"
    if mode == "replay":
        return ("replay of outputs recorded from a live local-model run: reproduces those outputs but is NOT an independent quality trial; "
                "measured model quality is in the labelled evaluation (eval/results/latest/report.md)")
    return "live local model; quality claims require the labelled evaluation"


def _rate(num: int, den: int) -> float | None:
    return round(num / den, 4) if den else None


def _cell(rows: list[dict], n_eligible: int) -> dict:
    ok = [r for r in rows if r["status"] == "ok"]
    n_ok = len(ok)
    flags = [json.loads(r["flags_json"] or "[]") for r in ok]
    present = sum(1 for r in ok if r["kasparro_status"] in ("mentioned", "recommended"))
    scores = [r["score"] for r in ok]
    return {
        "eligible": n_eligible, "successful": n_ok,
        "failed": sum(1 for r in rows if r["status"] == "failed"),
        "skipped": sum(1 for r in rows if r["status"] == "skipped"),
        "coverage": _rate(n_ok, n_eligible),
        "denominator_for_rates": n_ok,
        "present": present, "present_rate": _rate(present, n_ok),
        "recommended": sum(1 for r in ok if r["kasparro_status"] == "recommended"),
        "recommended_rate": _rate(sum(1 for r in ok if r["kasparro_status"] == "recommended"), n_ok),
        "negative": sum(1 for r in ok if r["negative"]),
        "own_domain_cited": sum(1 for r in ok if r["own_domain_cited"]),
        "wrong_entity_lookalike": sum(1 for f in flags if any(x.startswith("lookalike_names_present") for x in f)),
        "decided_by_rules_without_model": sum(1 for f in flags if "absent_decided_by_rules_no_model_call" in f),
        "mean_score": round(sum(scores) / n_ok, 1) if n_ok else None,
        "mean_score_coverage": round(sum(r["score_coverage"] for r in ok) / n_ok, 2) if n_ok else None,
        "low_n": n_ok < LOW_N,
    }


def build_content(conn: sqlite3.Connection, analysis_id: str, title: str) -> dict:
    run = conn.execute("SELECT * FROM analysis_runs WHERE analysis_id=?", (analysis_id,)).fetchone()
    ds = conn.execute("SELECT * FROM datasets WHERE dataset_id=?", (run["dataset_id"],)).fetchone()
    cfg = json.loads(run["config_json"])
    rows = [dict(r) for r in conn.execute(
        "SELECT s.engine, s.prompt_id, r.status, r.kasparro_status, r.negative, r.own_domain_cited, r.score, "
        "r.score_coverage, r.flags_json, p.text AS prompt_text "
        "FROM response_results r JOIN responses s ON s.dataset_id=r.dataset_id AND s.response_id=r.response_id "
        "JOIN prompts p ON p.dataset_id=s.dataset_id AND p.prompt_id=s.prompt_id "
        "WHERE r.dataset_id=? AND r.config_hash=?", (run["dataset_id"], run["config_hash"]))]
    jobs = {r["status"]: r["n"] for r in conn.execute(
        "SELECT status, count(*) n FROM analysis_jobs WHERE analysis_id=? GROUP BY status", (analysis_id,))}
    eligible = sum(jobs.values())

    by: dict[tuple, list[dict]] = defaultdict(list)
    for r in rows:
        grp = "branded" if is_branded(r.pop("prompt_text")) else "unbranded"
        intent = "intent:" + intent_of(r["prompt_id"])
        scopes = [grp, "all", intent]
        if grp == "branded":        # inclusion is expected when the prompt names the brand: read intent within that group
            scopes.append("branded_" + intent)
        for eng in (r["engine"], "all"):
            for g in scopes:
                by[(eng, g)].append(r)

    cells = {}
    for (eng, grp), rs in sorted(by.items()):
        cells[f"{eng}/{grp}"] = _cell(rs, len(rs))      # eligible = rows stored (every response has one)

    # same-prompt comparability: prompts with a successful result from all three engines
    ok_engines: dict[str, set] = defaultdict(set)
    for r in rows:
        if r["status"] == "ok":
            ok_engines[r["prompt_id"]].add(r["engine"])
    paired = sum(1 for e in ok_engines.values() if len(e) == len(ENGINES))

    return {
        "title": title,
        "summary": "",
        "provenance": {
            "analysis_id": analysis_id, "dataset_id": run["dataset_id"], "run_id": ds["run_id"],
            "execution_mode": run["execution_mode"], "model": cfg.get("model"),
            "prompt_version": cfg.get("prompt_version"), "scoring_version": cfg.get("scoring_version"),
            "verifier_version": cfg.get("verifier_version"), "category_version": CATEGORY_VERSION,
            "skip_model_when_absent": cfg.get("skip_model_when_absent", False), "config_hash": run["config_hash"],
            "capture": "historical snapshot, 2026-07-31, India/en via DataForSEO; not a current ranking",
            "quality_note": _quality_note(run["execution_mode"]),
        },
        "coverage": {
            "eligible": eligible, "successful": jobs.get("done", 0), "failed": jobs.get("failed", 0),
            "skipped": jobs.get("skipped", 0), "paired_prompts_all_engines_ok": paired,
            "prompts": ds["prompt_count"], "engines": list(ENGINES),
        },
        "aggregates": {
            "definitions": ("rates use successful analyses as denominator; failed/skipped are counted separately and "
                            "are never scored as zero; 'branded' = prompt names Kasparro; 'intent:*' = category_v1 "
                            "hand-assigned intent; 'branded_intent:*' = that intent among prompts naming Kasparro; cells with fewer than 5 successful analyses carry low_n=true"),
            "intents": {k: {"definition": v, "prompts": sum(1 for a in load_categories()["assignments"].values() if a == k)}
                        for k, v in load_categories()["intents"].items()},
            "cells": cells,
        },
        "diagnostics": [],
        "remedies": [],
    }
