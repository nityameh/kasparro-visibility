"""Tests of the EVALUATION MACHINERY (grading arithmetic, gold integrity, failure visibility).

These are software tests: they use scripted providers and synthetic cases. They say nothing about model quality;
model quality is what `python -m app.evaluation.run` measures against the hand labels.
"""
import copy
import json
import sqlite3
from pathlib import Path

import pytest

from app.analysis.pipeline import AnalysisConfig
from app.analysis.providers.fault import FaultProvider
from app.evaluation import harness, metrics as M
from app.evaluation.gold import GOLD_PATH, check_integrity, load_gold, load_pack_sources
from app.evaluation.run import main as run_main

ROOT = Path(__file__).resolve().parents[1]


# ---------------------------------------------------------------- arithmetic, checked by hand
def test_prf_hand_computed():
    p = M.prf(tp=3, fp=1, fn=2)
    assert (p["precision"], p["recall"]) == (0.75, 0.6)
    assert round(p["f1"], 4) == round(2 * 0.75 * 0.6 / 1.35, 4)
    assert M.prf(0, 0, 0)["precision"] is None                   # nothing predicted, nothing expected: undefined, not 0 or 1


def test_status_metrics_failed_counts_as_a_miss_never_a_correct_label():
    pairs = [("mentioned", "mentioned"), ("mentioned", M.FAILED), ("absent", "absent"), ("recommended", "mentioned")]
    m = M.status_metrics(pairs)
    assert m["accuracy"] == 0.5
    assert m["per_class"]["mentioned"]["tp"] == 1 and m["per_class"]["mentioned"]["fn"] == 1 and m["per_class"]["mentioned"]["fp"] == 1
    assert m["per_class"]["recommended"]["recall"] == 0.0
    assert m["confusion"]["mentioned"][M.FAILED] == 1


def test_bool_metrics_none_is_a_miss_not_a_false_alarm():
    m = M.bool_metrics([(True, True), (True, None), (False, None), (False, True), (False, False)])
    assert (m["tp"], m["fn"], m["fp"], m["tn"]) == (1, 1, 1, 1)


def test_competitor_matching_is_tolerant_but_one_to_one():
    r = M.match_competitors(["Peec", "profound", "Profound", "Notion"], ["Peec AI", "Profound"])
    assert r == {"tp": 2, "fp": 2, "fn": 0}                      # second 'Profound' cannot reuse the same gold entry
    assert M.competitor_metrics([(["A1x"], None)])["recall"] == 0.0   # failed analysis -> every gold competitor missed
    assert M.jaccard(["Peec AI", "Profound"], ["profound", "PEEC AI"]) == 1.0 and M.jaccard([], []) == 1.0


# ---------------------------------------------------------------- deterministic score table
def test_score_arithmetic_table_passes_and_detects_tampering(tmp_path):
    ok = harness.check_score_arithmetic(ROOT / "eval" / "score_cases_v1.json")
    assert ok["ok"] and ok["cases"] == 12
    doc = json.loads((ROOT / "eval" / "score_cases_v1.json").read_text(encoding="utf-8"))
    doc["cases"][3]["expected_score"] += 0.1
    bad = tmp_path / "t.json"; bad.write_text(json.dumps(doc), encoding="utf-8")
    r = harness.check_score_arithmetic(bad)
    assert not r["ok"] and r["mismatches"][0]["id"] == "S04"


def test_stored_scores_are_rederived_from_stored_components():
    conn = sqlite3.connect(":memory:"); conn.row_factory = sqlite3.Row
    conn.execute("CREATE TABLE response_results (response_id, dataset_id, config_hash, status, score, score_coverage, components_json)")
    comps = [{"weight": 25, "observable": True, "points": 25}, {"weight": 35, "observable": True, "points": 0},
             {"weight": 15, "observable": False, "points": None}, {"weight": 15, "observable": True, "points": 15},
             {"weight": 10, "observable": True, "points": 0}]
    good = round(100 * 40 / 85, 1)
    conn.execute("INSERT INTO response_results VALUES ('a','d','h','ok',?,0.85,?)", (good, json.dumps(comps)))
    conn.execute("INSERT INTO response_results VALUES ('b','d','h','ok',99.0,0.85,?)", (json.dumps(comps),))
    r = harness.check_stored_scores(conn, "d", "h")
    assert r["checked"] == 2 and r["mismatches"] == ["b"]


# ---------------------------------------------------------------- gold file
def test_gold_file_is_well_formed_and_splits_are_disjoint():
    meta, cases = load_gold()
    ids = [c["case_id"] for c in cases]
    assert len(ids) == len(set(ids)) >= 15
    assert len({c["response_id"] for c in cases}) == len(cases)            # no response labelled twice (no tune/final leakage)
    assert {c["split"] for c in cases} == {"tune", "final", "edge"}
    supplied = [c for c in cases if c["source"] == "supplied"]
    assert len(supplied) >= 12 and {c["engine"] for c in supplied} == {"aimode", "chatgpt", "gemini"}
    assert len({c["intent"] for c in supplied}) >= 3                        # several prompt categories
    assert sum(1 for c in cases if c["split"] == "edge") == 3
    assert all(c["source"] == "synthetic" and c["notes"].startswith("SYNTHETIC") for c in cases if c["split"] == "edge")
    labels = {c["labels"]["kasparro_status"] for c in supplied}
    assert labels == {"absent", "mentioned", "recommended"}
    assert any(c["labels"]["negative"] for c in supplied) and any(c["labels"]["own_domain_cited"] for c in supplied)


def test_gold_integrity_on_synthetic_cases_and_detects_corruption():
    _, cases = load_gold()
    edge = [c for c in cases if c["split"] == "edge"]
    assert check_integrity(edge, None) == []
    broken = copy.deepcopy(edge)
    broken[0]["evidence"][0]["excerpt"] = "text that is not in the answer"
    assert any("not found" in p for p in check_integrity(broken, None))
    broken = copy.deepcopy(edge)
    broken[1]["labels"]["kasparro_status"] = "mentioned"                    # present label without mention evidence
    assert any("needs a 'mention'" in p for p in check_integrity(broken, None))
    broken = copy.deepcopy(edge)
    broken[0]["evidence"] = [e for e in broken[0]["evidence"] if e["label"] != "negative"]
    assert any("negative label needs" in p for p in check_integrity(broken, None))


def test_supplied_gold_matches_the_pack_when_present():
    from app.config import load_settings
    s = load_settings()
    try:
        packs = load_pack_sources(s.pack_dir)
    except FileNotFoundError:
        pytest.skip("supplied pack not available on this machine")
    _, cases = load_gold()
    assert check_integrity(cases, packs) == []


# ---------------------------------------------------------------- failures stay visible end to end
def _case(cid, status, comps=()):
    return {"case_id": cid, "split": "edge", "source": "synthetic", "response_id": cid, "prompt_id": "synthetic:" + cid,
            "engine": "synthetic", "intent": "n/a", "question": "q", "answer_text": "Kasparro is a firm. Profound too.",
            "citations": [], "ambiguous": False, "notes": "",
            "labels": {"kasparro_status": status, "negative": False, "own_domain_cited": False, "competitors": list(comps),
                       "lookalike_named": False}, "evidence": []}


def test_grade_counts_failures_as_misses_and_reports_both_views():
    cases = [_case("a", "mentioned", ["Profound"]), _case("b", "mentioned", ["Profound"])]
    ok = json.dumps({"kasparro_status": "mentioned", "negative": False, "recommendation_rank": None,
                     "competitors": ["Profound"], "evidence": []})
    prov = FaultProvider([("ok", ok), "malformed"])                         # case a succeeds, case b fails permanently
    cfg = AnalysisConfig("stub", "fault-injector")
    rows = harness.run_system(prov, cfg, cases, None, max_retries=0, timeout_s=5, max_output_tokens=300, sleep=lambda s: None)
    g = harness.grade(rows, cases)
    assert (g["eligible"], g["successful"], g["failed"], g["skipped"]) == (2, 1, 1, 0)
    assert g["failures"][0]["case_id"] == "b"
    assert g["successful_only"]["status"]["per_class"]["mentioned"]["recall"] == 1.0
    assert g["end_to_end"]["status"]["per_class"]["mentioned"]["recall"] == 0.5          # the failure is a miss
    assert g["end_to_end"]["competitors"]["recall"] == 0.5


def test_cli_without_pack_reports_integrity_problem_and_still_writes_report(tmp_path, monkeypatch):
    monkeypatch.setenv("PACK_DIR", str(tmp_path / "no-pack"))
    rc = run_main(["--model-mode", "none", "--label", "t", "--out", str(tmp_path)])
    assert rc == 1                                                          # not silently green: supplied cases were not evaluated
    text = (tmp_path / "t" / "report.md").read_text(encoding="utf-8")
    assert "NOT evaluated" in text and "baseline (keyword stub)" in text and "score arithmetic" in text.lower()
