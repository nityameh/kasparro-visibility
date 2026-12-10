"""The delivered analysis output (output/analysis_output.json) is internally consistent and honestly labelled.

Software checks on a generated artifact: structure, claim arithmetic, remedy-to-diagnostic links, labelling. They do
not judge whether the explanations are right: that is the human reviewer's job (see README)."""
import copy
import json
from pathlib import Path

import pytest

from app.report.claims import check_claims
from app.report.schema import ReportContent

OUT = Path(__file__).resolve().parents[1] / "output" / "analysis_output.json"


@pytest.fixture(scope="module")
def doc():
    if not OUT.is_file():
        pytest.skip("run scripts/build_findings.py first")
    return json.loads(OUT.read_text(encoding="utf-8"))


def content(doc):
    return {"title": "t", "provenance": doc["provenance"], "coverage": doc["coverage"], "aggregates": doc["scores_and_coverage"],
            "diagnostics": doc["diagnostics"], "remedies": doc["remedies"]}


def test_three_diagnostics_three_remedies_valid_and_linked(doc):
    assert len(doc["diagnostics"]) == 3 and len(doc["remedies"]) == 3
    ReportContent.model_validate(content(doc))                              # schema + remedies cite real diagnostics
    cited = {d for r in doc["remedies"] for d in r["supporting_diagnostics"]}
    assert cited == {d["id"] for d in doc["diagnostics"]}                   # every finding drives a remedy
    assert sorted(r["priority"] for r in doc["remedies"]) == [1, 2, 3]


def test_every_number_a_diagnostic_states_matches_the_computed_results(doc):
    assert all(d["claims"] and d["evidence"] for d in doc["diagnostics"])
    assert check_claims(content(doc)) == []


def test_a_tampered_claim_is_detected(doc):
    bad = copy.deepcopy(content(doc))
    bad["diagnostics"][0]["claims"][0]["numerator"] -= 1                    # "74 of 75" instead of 75/75
    probs = check_claims(bad)
    assert len(probs) == 1 and "computed result is 75/75" in probs[0]["problem"]


def test_remedies_are_investigations_or_actions_with_measurable_validation_and_no_promises(doc):
    for r in doc["remedies"]:
        assert r["effort"] in ("low", "medium", "high") and r["uncertainty"] and len(r["validation_step"]) > 40
        assert "guarantee" not in (r["expected_benefit"] + r["action"]).lower()
    assert any("INVESTIGATION" in r["action"] for r in doc["remedies"])      # evidence inadequate -> investigate first


def test_output_is_labelled_a_draft_with_its_execution_mode_and_coverage(doc):
    assert "NOT human-reviewed" in doc["review_status"]
    assert doc["provenance"]["execution_mode"] in ("replay", "live_local", "stub")
    assert "quality_note" in doc["provenance"]
    cov = doc["coverage"]
    assert cov["eligible"] == cov["successful"] + cov["failed"] + cov["skipped"] == 150
    assert "all/all" in doc["scores_and_coverage"]["cells"] and doc["scores_and_coverage"]["cells"]["all/all"]["mean_score_coverage"] is not None
