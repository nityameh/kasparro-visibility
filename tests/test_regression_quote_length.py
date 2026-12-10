"""Regression: a live run FAILED prompt 004 (AI Mode) because the model returned one evidence quote longer than the
500-character limit, and the strict schema rejected the whole labelling on all 3 attempts.

Diagnosis: the quote is supporting evidence, not the label. Failing the response erased a valid judgement over a
formatting fault. Fix (verify_v2): drop only the over-long item, record the drop in the flags, and let the verifier
treat the claim as unsupported (conservative downgrade). Controlled synthetic case, scripted provider."""
import json

from app.analysis.pipeline import AnalysisConfig, analyse_one
from app.analysis.providers.fault import FaultProvider
from app.analysis.schema import MAX_QUOTE_CHARS
from app.analysis.structured import parse_extraction

CFG = AnalysisConfig("stub", "fault-injector")
KW = dict(max_retries=0, timeout_s=5, max_output_tokens=400, sleep=lambda s: None)
TEXT = "Kasparro is a young company. " + "It is discussed widely. " * 40 + "Profound is bigger."


def payload(status, quote):
    return json.dumps({"kasparro_status": status, "negative": False, "recommendation_rank": None, "competitors": ["Profound"],
                       "evidence": [{"label": "recommendation", "quote": quote}, {"label": "mention", "quote": "Kasparro is a young company."}]})


def test_overlong_quote_is_dropped_not_fatal():
    ex = parse_extraction(payload("mentioned", "x" * (MAX_QUOTE_CHARS + 1)))
    assert len(ex.evidence) == 1 and ex._dropped_evidence == 1


def test_pipeline_keeps_the_label_and_flags_the_drop():
    o = analyse_one({"response_id": "r", "capture_status": "captured", "answer_text": TEXT}, "q", [],
                    FaultProvider([("ok", payload("mentioned", "y" * 600))]), CFG, **KW)
    assert o.result["status"] == "ok" and o.result["kasparro_status"] == "mentioned"
    assert "evidence_dropped_too_long:1" in o.result["flags"]


def test_dropping_evidence_can_only_make_a_claim_weaker():
    o = analyse_one({"response_id": "r", "capture_status": "captured", "answer_text": TEXT}, "q", [],
                    FaultProvider([("ok", payload("recommended", "y" * 600))]), CFG, **KW)
    assert o.result["status"] == "ok" and o.result["kasparro_status"] == "mentioned"        # unsupported recommendation downgraded
    assert "recommendation_unsupported_downgraded" in o.result["flags"]


def test_other_schema_violations_still_fail():
    bad = json.dumps({"kasparro_status": "great", "negative": False, "recommendation_rank": None, "competitors": [], "evidence": []})
    o = analyse_one({"response_id": "r", "capture_status": "captured", "answer_text": TEXT}, "q", [], FaultProvider([("ok", bad)]), CFG, **KW)
    assert o.result["status"] == "failed" and o.result["score"] is None
