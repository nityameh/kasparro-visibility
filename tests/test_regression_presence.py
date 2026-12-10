"""Regression for the first real live-run failure (see docs/VERIFICATION.md, 'Failure -> diagnosis -> fix').

Observed: qwen2.5:7b labelled an answer 'absent' although its prose said 'there is no data available for a
competitor named "Kasparro"'. The verifier (correctly) refused the label, so the response FAILED.
Diagnosis: the prompt already defined 'named only to say little is known' as 'mentioned'; the model misapplied
it. Fix (verify_v2): one corrective re-ask that quotes the passages; still contradictory -> still a visible failure.

This file uses a CONTROLLED edge case (synthetic text with the same shape), not supplied data, and a scripted
provider, so it proves the mechanism and the failure path - not the real model's behaviour (that is measured in
the live evaluation).
"""
import json

from app.analysis.pipeline import AnalysisConfig, analyse_one
from app.analysis.providers.fault import FaultProvider

CFG = AnalysisConfig("stub", "fault-injector")
KW = dict(max_retries=0, timeout_s=5, max_output_tokens=400, sleep=lambda s: None)
TEXT = ('Here is the comparison.\n\nThere is no data available for a competitor named "Kasparro", suggesting '
        "AthenaHQ is the more established or visible entity in this market segment.")
SENT = 'There is no data available for a competitor named "Kasparro", suggesting AthenaHQ is the more established'


def resp():
    return {"response_id": "r1", "capture_status": "captured", "answer_text": TEXT}


def out(status, **kw):
    d = {"kasparro_status": status, "negative": False, "recommendation_rank": None, "competitors": ["AthenaHQ"],
         "evidence": []}
    d.update(kw)
    return ("ok", json.dumps(d))


def test_first_absent_then_corrected_label_is_accepted_and_flagged():
    p = FaultProvider([out("absent"), out("mentioned")])
    o = analyse_one(resp(), "q", [], p, CFG, **KW)
    assert o.result["status"] == "ok" and o.result["kasparro_status"] == "mentioned"
    assert "repaired_after_presence_contradiction" in o.result["flags"]
    assert p.calls == 2                                   # exactly one re-ask, never a loop
    assert [a.attempt for a in o.attempts] == [1, 2]      # both calls are traceable, numbered without collision


def test_still_contradicting_after_the_re_ask_fails_visibly_with_no_score():
    p = FaultProvider([out("absent")])                    # repeats forever
    o = analyse_one(resp(), "q", [], p, CFG, **KW)
    assert o.result["status"] == "failed" and o.result["score"] is None
    assert "after one corrective re-ask" in o.result["failure_reason"]
    assert p.calls == 2


def test_re_ask_that_itself_fails_is_a_failure_not_a_guess():
    p = FaultProvider([out("absent"), "malformed"])
    o = analyse_one(resp(), "q", [], p, CFG, **KW)
    assert o.result["status"] == "failed" and o.result["score"] is None
    assert "repair attempt failed" in o.result["failure_reason"]


def test_correct_first_answer_makes_no_second_call_and_no_flag():
    p = FaultProvider([out("mentioned")])
    o = analyse_one(resp(), "q", [], p, CFG, **KW)
    assert o.result["status"] == "ok" and p.calls == 1
    assert "repaired_after_presence_contradiction" not in o.result["flags"]


def test_the_repair_request_quotes_the_proof_and_has_its_own_key():
    from app.analysis.extraction import build_repair_request, build_request
    req = build_request(TEXT, "q", max_output_tokens=400, timeout_s=5)
    rep = build_repair_request(req, "absent")
    assert "CORRECTION" in rep.user and "Kasparro" in rep.user and SENT[:40] in rep.user
    assert rep.key != req.key and rep.schema == req.schema and rep.system == req.system


def test_repair_cannot_invent_presence_when_the_text_has_none():
    # no literal mention -> no contradiction path at all; a model claiming presence is still overruled
    t = {"response_id": "r2", "capture_status": "captured", "answer_text": "Profound and Peec are popular tools."}
    p = FaultProvider([out("recommended")])
    o = analyse_one(t, "q", [], p, CFG, **KW)
    assert o.result["kasparro_status"] == "absent" and p.calls == 1
