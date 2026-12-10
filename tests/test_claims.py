"""Do diagnostics carry supporting evidence, and do remedies follow from them? (software tests, synthetic data)"""
import copy

from app.report.claims import check_claims
from tests.test_review import A, FINDINGS, diag, edit, env, new_report, remedy  # noqa: F401  (env is a fixture)


def claim(engine="chatgpt", scope="all", measure="present", n=1, d=1):
    return {"engine": engine, "scope": scope, "measure": measure, "numerator": n, "denominator": d}


def findings(claims):
    f = copy.deepcopy(FINDINGS)
    f["diagnostics"][0]["claims"] = claims
    return f


def test_correct_claims_pass(env):
    c, clock, aid, s = env
    rid, et = new_report(c, aid)
    r = edit(c, rid, et, findings([claim(), claim("gemini", "all", "absent"), claim("all", "branded", "present", 2, 3)]))
    assert r.status_code == 200, r.text


def test_wrong_number_is_refused_with_the_computed_value(env):
    c, clock, aid, s = env
    rid, et = new_report(c, aid)
    r = edit(c, rid, et, findings([claim("gemini", "all", "present", 1, 1)]))      # gemini answer never names Kasparro
    assert r.status_code == 422
    err = r.json()["error"]
    assert err["code"] == "unsupported_claim"
    assert "computed result is 0/1" in err["details"][0]["problem"]


def test_claim_about_a_cell_that_does_not_exist_is_refused(env):
    c, clock, aid, s = env
    rid, et = new_report(c, aid)
    r = edit(c, rid, et, findings([claim("chatgpt", "intent:pricing_commitment")]))     # no such prompts in this dataset
    assert r.status_code == 422 and "no computed cell" in r.json()["error"]["details"][0]["problem"]


def test_evidence_from_the_wrong_response_is_refused(env):
    c, clock, aid, s = env
    rid, et = new_report(c, aid)
    f = copy.deepcopy(FINDINGS)
    f["diagnostics"] = [diag(excerpt="Profound is popular.", rid="x0")]            # that sentence is in x1, not x0
    r = edit(c, rid, et, f)
    assert r.status_code == 422 and r.json()["error"]["code"] == "unsupported_evidence"


def test_remedy_must_follow_from_a_real_diagnostic(env):
    c, clock, aid, s = env
    rid, et = new_report(c, aid)
    f = copy.deepcopy(FINDINGS)
    f["remedies"] = [remedy(dids=("D7",))]
    assert edit(c, rid, et, f).status_code == 422


def test_claims_checker_alone_never_trusts_typed_numbers():
    content = {"aggregates": {"cells": {"gemini/unbranded": {"denominator_for_rates": 25, "present": 0, "recommended": 0, "negative": 0,
                                                              "own_domain_cited": 0, "wrong_entity_lookalike": 0}}},
               "diagnostics": [{"claims": [claim("gemini", "unbranded", "absent", 25, 25), claim("gemini", "unbranded", "absent", 24, 25)]}]}
    probs = check_claims(content)
    assert len(probs) == 1 and probs[0]["field"] == "diagnostics[0].claims[1]"
