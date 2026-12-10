"""Run analysis systems over the gold cases and grade them against the hand labels.

Systems compared on the SAME cases:
  baseline  keyword stub provider (no model): the simple baseline the brief asks for
  model     the real pipeline with a model provider: live_local (Ollama) or replay of a live recording

Two views are always reported, because they answer different questions:
  successful-only   metrics over analyses that produced a result
  end-to-end        a failed/skipped analysis counts as a MISS (never as a correct label), so failures stay visible
"""
from __future__ import annotations

import json
import time
from pathlib import Path

from app.analysis.pipeline import AnalysisConfig, analyse_one
from app.analysis.providers.base import LLMProvider
from app.analysis.scoring import ScoreInputs, compute_score

from . import metrics as M
from .gold import Source, resolve


def predicted(outcome: dict) -> dict | None:
    if outcome["status"] != "ok":
        return None
    flags = outcome.get("flags", [])
    return {"kasparro_status": outcome["kasparro_status"], "negative": bool(outcome["negative"]),
            "own_domain_cited": bool(outcome["own_domain_cited"]), "competitors": list(outcome["competitors"]),
            "lookalike_named": any(f.startswith("lookalike_names_present") for f in flags),
            "score": outcome["score"], "score_coverage": outcome["score_coverage"], "flags": flags}


def run_system(provider: LLMProvider, cfg: AnalysisConfig, cases: list[dict], packs, *, max_retries: int,
               timeout_s: float, max_output_tokens: int, sleep=None) -> list[dict]:
    rows = []
    for c in cases:
        src: Source = resolve(c, packs)
        t0 = time.monotonic()
        o = analyse_one({"response_id": src.response_id, "answer_text": src.answer_text,
                         "capture_status": src.capture_status}, src.question, src.citations, provider, cfg,
                        max_retries=max_retries, timeout_s=timeout_s, max_output_tokens=max_output_tokens,
                        **({"sleep": sleep} if sleep else {}))
        r = o.result
        rows.append({"case_id": c["case_id"], "split": c["split"], "status": r["status"], "failure_reason": r.get("failure_reason"),
                     "pred": predicted(r), "latency_ms": r.get("latency_ms"), "model": r.get("model"),
                     "model_calls": len(o.attempts), "wall_s": round(time.monotonic() - t0, 2)})
    return rows


def grade(rows: list[dict], cases: list[dict]) -> dict:
    by_id = {c["case_id"]: c for c in cases}
    n = len(rows)
    ok = [r for r in rows if r["status"] == "ok"]
    out = {"eligible": n, "successful": len(ok), "failed": sum(1 for r in rows if r["status"] == "failed"),
           "skipped": sum(1 for r in rows if r["status"] == "skipped"),
           "failures": [{"case_id": r["case_id"], "reason": r["failure_reason"]} for r in rows if r["status"] != "ok"]}

    def views(subset: list[dict], end_to_end: bool) -> dict:
        s_pairs, n_pairs, o_pairs, l_pairs, c_rows = [], [], [], [], []
        for r in subset:
            g = by_id[r["case_id"]]["labels"]
            p = r["pred"]
            s_pairs.append((g["kasparro_status"], p["kasparro_status"] if p else M.FAILED))
            n_pairs.append((g["negative"], p["negative"] if p else None))
            o_pairs.append((g["own_domain_cited"], p["own_domain_cited"] if p else None))
            l_pairs.append((g["lookalike_named"], p["lookalike_named"] if p else None))
            c_rows.append((g["competitors"], p["competitors"] if p else None))
        return {"status": M.status_metrics(s_pairs), "negative": M.bool_metrics(n_pairs),
                "own_domain_cited": M.bool_metrics(o_pairs), "lookalike_named": M.bool_metrics(l_pairs),
                "competitors": M.competitor_metrics(c_rows)}

    out["successful_only"] = views(ok, False) if ok else None
    out["end_to_end"] = views(rows, True) if rows else None
    out["disagreements"] = [
        {"case_id": r["case_id"], "ambiguous": by_id[r["case_id"]]["ambiguous"],
         "gold": by_id[r["case_id"]]["labels"]["kasparro_status"], "pred": r["pred"]["kasparro_status"],
         "gold_negative": by_id[r["case_id"]]["labels"]["negative"], "pred_negative": r["pred"]["negative"]}
        for r in ok if (r["pred"]["kasparro_status"] != by_id[r["case_id"]]["labels"]["kasparro_status"]
                        or r["pred"]["negative"] != by_id[r["case_id"]]["labels"]["negative"])]
    lat = [r["latency_ms"] for r in ok if r["latency_ms"]]
    out["latency_ms"] = {"calls": len(lat), "mean": round(sum(lat) / len(lat)) if lat else None, "max": max(lat) if lat else None}
    return out


def check_score_arithmetic(path: Path) -> dict:
    """Compare compute_score with the hand-calculated table. Independent of the model and of any gold label."""
    doc = json.loads(Path(path).read_text(encoding="utf-8"))
    bad, n = [], 0
    for c in doc["cases"]:
        n += 1
        i = c["inputs"]
        got = compute_score(ScoreInputs(i["status"], i["negative"], i["rank"], i["own"]))
        if got["score"] != c["expected_score"] or got["coverage"] != c["expected_coverage"]:
            bad.append({"id": c["id"], "expected": [c["expected_score"], c["expected_coverage"]],
                        "got": [got["score"], got["coverage"]]})
    return {"scoring_version": doc["scoring_version"], "cases": n, "mismatches": bad, "ok": not bad}


def check_stored_scores(conn, dataset_id: str, config_hash: str) -> dict:
    """Re-derive every stored score from its stored components: score == 100 * earned / observable weight."""
    bad, n = [], 0
    for r in conn.execute("SELECT response_id, score, score_coverage, components_json FROM response_results "
                          "WHERE dataset_id=? AND config_hash=? AND status='ok'", (dataset_id, config_hash)):
        n += 1
        comps = json.loads(r["components_json"])
        obs = sum(c["weight"] for c in comps if c["observable"])
        earned = sum(c["points"] for c in comps if c["observable"])
        if abs(100.0 * earned / obs - r["score"]) > 0.051 or abs(obs / 100.0 - r["score_coverage"]) > 0.0051:
            bad.append(r["response_id"])
    return {"checked": n, "mismatches": bad, "ok": not bad}
