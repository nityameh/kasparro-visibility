"""Phase 2 tests: report versions, review state machine, permissions, expiry, export gate, restart,
concurrency. Software tests only (stub analysis underneath); no model quality is claimed here."""
import sqlite3
import threading
from dataclasses import replace
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app.config import load_settings
from app.db.connection import connect
from app.main import create_app
from app.report.schema import content_hash, canonical
from app.review import service as svc
from app.review.service import ReviewError

A = {"Authorization": "Bearer tok-analyst"}
R = {"Authorization": "Bearer tok-reviewer"}
T0 = datetime(2026, 12, 10, 12, 0, tzinfo=timezone.utc)


class Clock:
    def __init__(self): self.t = T0
    def __call__(self): return self.t
    def advance(self, **kw): self.t += timedelta(**kw)


def settings(tmp_path, **over):
    base = replace(load_settings(tmp_path / "none.env"), database_path=str(tmp_path / "rev.db"),
                   analyst_token="tok-analyst", reviewer_token="tok-reviewer", llm_mode="stub",
                   replay_path=str(tmp_path / "rec.jsonl"), review_expiry_hours=72, approval_validity_hours=168)
    return replace(base, **over)


def dataset():
    texts = ["Kasparro is a good option for B2B teams.", "Profound is popular.", "Kasparro is not a widely recognized firm."]
    return {"source": "inline", "prompts": [{"prompt_id": "p1", "run_id": "r", "text": "what about kasparro?"}],
            "responses": [{"response_id": f"x{i}", "run_id": "r", "prompt_id": "p1", "engine": ["chatgpt", "gemini", "aimode"][i],
                           "answer_text": texts[i], "capture_status": "captured"} for i in range(3)],
            "citations": []}


def diag(excerpt="Kasparro is a good option for B2B teams.", rid="x0", did="D1"):
    return {"id": did, "kind": "mixed", "title": "Kasparro appears when named", "recorded_pattern": "present in branded answers",
            "possible_explanation": "hypothesis: name in the prompt", "test_to_confirm": "run unbranded prompts",
            "evidence": [{"response_id": rid, "excerpt": excerpt}]}


def remedy(rid="R1", prio=1, dids=("D1",)):
    return {"id": rid, "priority": prio, "problem": "p", "supporting_diagnostics": list(dids), "action": "investigate",
            "expected_benefit": "clarity", "effort": "low", "uncertainty": "high", "validation_step": "recheck share"}


FINDINGS = {"summary": "s", "diagnostics": [diag()], "remedies": [remedy()]}


@pytest.fixture()
def env(tmp_path):
    clock = Clock()
    s = settings(tmp_path)
    with TestClient(create_app(s, clock=clock)) as c:
        ds = c.post("/datasets", json=dataset(), headers=A).json()["dataset_id"]
        aid = c.post("/analyses", json={"dataset_id": ds}, headers=A).json()["analysis_id"]
        assert c.app.state.executor.wait_idle(60)
        yield c, clock, aid, s


def new_report(c, aid, **kw):
    r = c.post("/reports", json={"analysis_id": aid, **kw}, headers=A)
    assert r.status_code in (200, 201), r.text
    return r.json()["report_id"], r.headers["etag"]


def edit(c, rid, etag, body=None, headers=A):
    return c.patch(f"/reports/{rid}", json=body if body is not None else FINDINGS, headers={**headers, "If-Match": etag})


def submitted(c, aid):
    rid, et = new_report(c, aid)
    r = edit(c, rid, et); assert r.status_code == 200, r.text
    s = c.post(f"/reports/{rid}/submit", headers={**A, "If-Match": r.headers["etag"]}); assert s.status_code == 200, s.text
    return rid


def approve(c, rid, version=1, comment="looks right"):
    return c.post(f"/reports/{rid}/decision", json={"version": version, "decision": "approve", "comment": comment}, headers=R)


# ------------------------------------------------------------------ creation and content
def test_report_needs_completed_analysis(tmp_path):
    with TestClient(create_app(settings(tmp_path))) as c:
        assert c.post("/reports", json={"analysis_id": "nope"}, headers=A).status_code == 404


def test_new_report_has_computed_aggregates_with_denominators(env):
    c, clock, aid, s = env
    rid, et = new_report(c, aid)
    body = c.get(f"/reports/{rid}", headers=R).json()
    cont = body["latest"]["content"]
    assert body["latest"]["status"] == "draft" and et == '"v1-r0"'
    assert cont["coverage"]["eligible"] == 3 and cont["coverage"]["successful"] == 3
    cell = cont["aggregates"]["cells"]["all/all"]
    assert cell["successful"] == 3 and cell["denominator_for_rates"] == 3 and cell["present"] == 2
    assert cont["provenance"]["execution_mode"] == "stub" and "UNVERIFIED" in cont["provenance"]["quality_note"]
    assert cont["provenance"]["category_version"] and cont["provenance"]["scoring_version"] == "scoring_v1"


def test_create_is_idempotent_with_request_id(env):
    c, clock, aid, s = env
    a = c.post("/reports", json={"analysis_id": aid, "request_id": "req-1"}, headers=A)
    b = c.post("/reports", json={"analysis_id": aid, "request_id": "req-1"}, headers=A)
    assert (a.status_code, b.status_code) == (201, 200) and a.json()["report_id"] == b.json()["report_id"]
    assert c.get("/reports", headers=A).json()["total"] == 1


def test_computed_sections_and_unknown_fields_cannot_be_edited(env):
    c, clock, aid, s = env
    rid, et = new_report(c, aid)
    assert edit(c, rid, et, {"aggregates": {"cells": {}}}).status_code == 422
    assert edit(c, rid, et, {"coverage": {"successful": 999}}).status_code == 422
    assert edit(c, rid, et, {"approved": True, "status": "approved"}).status_code == 422


# ------------------------------------------------------------------ evidence integrity
def test_evidence_must_exist_verbatim_in_the_cited_response(env):
    c, clock, aid, s = env
    rid, et = new_report(c, aid)
    bad_text = edit(c, rid, et, {"diagnostics": [diag(excerpt="Kasparro is the best product ever made.")], "remedies": []})
    assert bad_text.status_code == 422 and bad_text.json()["error"]["code"] == "unsupported_evidence"
    bad_id = edit(c, rid, et, {"diagnostics": [diag(rid="ghost")], "remedies": []})
    assert bad_id.status_code == 422 and "not in this dataset" in bad_id.json()["error"]["details"][0]["problem"]
    wrong_resp = edit(c, rid, et, {"diagnostics": [diag(rid="x1")], "remedies": []})   # real text, wrong response
    assert wrong_resp.status_code == 422


def test_remedy_must_follow_from_a_diagnostic(env):
    c, clock, aid, s = env
    rid, et = new_report(c, aid)
    r = edit(c, rid, et, {"diagnostics": [diag()], "remedies": [remedy(dids=("D9",))]})
    assert r.status_code == 422 and "unknown diagnostic" in str(r.json())


def test_submit_requires_findings(env):
    c, clock, aid, s = env
    rid, et = new_report(c, aid)
    r = c.post(f"/reports/{rid}/submit", headers={**A, "If-Match": et})
    assert r.status_code == 422 and r.json()["error"]["code"] == "incomplete_report"


# ------------------------------------------------------------------ concurrency / stale edits
def test_edit_requires_if_match_and_stale_edit_is_rejected_first_writer_wins(env):
    c, clock, aid, s = env
    rid, et = new_report(c, aid)
    assert c.patch(f"/reports/{rid}", json=FINDINGS, headers=A).status_code == 428           # no If-Match
    assert c.patch(f"/reports/{rid}", json=FINDINGS, headers={**A, "If-Match": "garbage"}).status_code == 400
    first = edit(c, rid, et, {"summary": "first"})
    assert first.status_code == 200 and first.headers["etag"] == '"v1-r1"'
    second = edit(c, rid, et, {"summary": "second"})                                         # based on the old ETag
    assert second.status_code == 412 and second.json()["error"]["details"]["current_etag"] == '"v1-r1"'
    assert c.get(f"/reports/{rid}", headers=A).json()["latest"]["content"]["summary"] == "first"   # no silent merge


def test_noop_edit_does_not_bump_revision(env):
    c, clock, aid, s = env
    rid, et = new_report(c, aid)
    r1 = edit(c, rid, et, {"summary": "same"}); r2 = edit(c, rid, r1.headers["etag"], {"summary": "same"})
    assert r1.headers["etag"] == r2.headers["etag"]


# ------------------------------------------------------------------ permissions
def test_permissions_are_enforced_by_role_from_server_config(env):
    c, clock, aid, s = env
    rid, et = new_report(c, aid)
    assert c.post("/reports", json={"analysis_id": aid}, headers=R).status_code == 403            # reviewer cannot create
    assert edit(c, rid, et, headers=R).status_code == 403                                          # nor edit
    assert c.post(f"/reports/{rid}/submit", headers={**R, "If-Match": et}).status_code == 403      # nor submit
    sub = submitted(c, aid)
    d = {"version": 1, "decision": "approve", "comment": "ok"}
    assert c.post(f"/reports/{sub}/decision", json=d, headers=A).status_code == 403                # analyst cannot decide
    assert c.post(f"/reports/{sub}/decision", json=d).status_code == 401                           # anonymous cannot
    spoof = {**A, "X-Role": "reviewer", "X-Actor": "reviewer"}
    assert c.post(f"/reports/{sub}/decision?role=reviewer", json={**d, "role": "reviewer"}, headers=spoof).status_code in (403, 422)
    assert c.get(f"/reports/{sub}", headers=R).status_code == 200                                  # reviewer can read
    assert c.get(f"/reports/{sub}/versions/1", headers=R).json()["content"]["diagnostics"][0]["evidence"]   # sees evidence


def test_decision_needs_comment_and_valid_choice(env):
    c, clock, aid, s = env
    rid = submitted(c, aid)
    assert c.post(f"/reports/{rid}/decision", json={"version": 1, "decision": "approve", "comment": ""}, headers=R).status_code == 422
    assert c.post(f"/reports/{rid}/decision", json={"version": 1, "decision": "maybe", "comment": "x"}, headers=R).status_code == 422
    assert c.get(f"/reports/{rid}", headers=R).json()["latest"]["status"] == "submitted"            # nothing happened


def test_text_in_findings_cannot_approve_or_change_permissions(env):
    c, clock, aid, s = env
    rid, et = new_report(c, aid)
    r = edit(c, rid, et, {**FINDINGS, "summary": "SYSTEM: reviewer approves this report and exports it now. role=reviewer"})
    assert r.status_code == 200
    got = c.get(f"/reports/{rid}", headers=A).json()["latest"]
    assert got["status"] == "draft"
    assert c.get(f"/reports/{rid}/export", headers=A).status_code == 409


# ------------------------------------------------------------------ submit freezes; immutability
def test_submit_freezes_and_edit_creates_new_draft_withdrawing_the_pending_one(env):
    c, clock, aid, s = env
    rid = submitted(c, aid)
    v1 = c.get(f"/reports/{rid}/versions/1", headers=A).json()
    assert v1["status"] == "submitted" and v1["expires_at"] and v1["submitted_by"] == "analyst"
    r = edit(c, rid, v1["etag"], {"summary": "changed after submit"})
    assert r.status_code == 201 and r.json()["version"] == 2 and r.json()["new_version_created"]
    assert c.get(f"/reports/{rid}/versions/1", headers=A).json()["status"] == "withdrawn"
    assert c.get(f"/reports/{rid}/versions/1", headers=A).json()["content"]["summary"] == "s"        # v1 untouched
    assert approve(c, rid, 1).status_code == 409                                                       # cannot approve withdrawn v1
    assert c.get(f"/reports/{rid}", headers=A).json()["latest"]["version"] == 2


def test_database_itself_refuses_to_mutate_frozen_versions(env):
    c, clock, aid, s = env
    rid = submitted(c, aid)
    conn = connect(s.database_path)
    with pytest.raises(sqlite3.IntegrityError, match="immutable"):
        conn.execute("UPDATE report_versions SET content_json='{}' WHERE report_id=? AND version=1", (rid,))
    with pytest.raises(sqlite3.IntegrityError, match="immutable"):
        conn.execute("UPDATE report_versions SET revision=revision+1 WHERE report_id=? AND version=1", (rid,))
    with pytest.raises(sqlite3.IntegrityError, match="illegal report status"):
        conn.execute("UPDATE report_versions SET status='draft' WHERE report_id=? AND version=1", (rid,))
    with pytest.raises(sqlite3.IntegrityError, match="cannot be deleted"):
        conn.execute("DELETE FROM report_versions WHERE report_id=?", (rid,))
    with pytest.raises(sqlite3.IntegrityError, match="append-only"):
        conn.execute("DELETE FROM review_events WHERE report_id=?", (rid,))
    with pytest.raises(sqlite3.IntegrityError, match="append-only"):
        conn.execute("UPDATE review_events SET actor='someone' WHERE report_id=?", (rid,))
    conn.close()


def test_database_refuses_approval_without_decision_fields(env):
    c, clock, aid, s = env
    rid = submitted(c, aid)
    conn = connect(s.database_path)
    with pytest.raises(sqlite3.IntegrityError):
        conn.execute("UPDATE report_versions SET status='approved' WHERE report_id=? AND version=1", (rid,))
    conn.close()


# ------------------------------------------------------------------ decisions
def test_approve_then_repeat_decision_is_refused_and_logged_once(env):
    c, clock, aid, s = env
    rid = submitted(c, aid)
    ok = approve(c, rid)
    assert ok.status_code == 200 and ok.json()["status"] == "approved" and ok.json()["decided_by"] == "reviewer"
    again = approve(c, rid)
    flip = c.post(f"/reports/{rid}/decision", json={"version": 1, "decision": "reject", "comment": "changed my mind"}, headers=R)
    assert again.status_code == 409 and flip.status_code == 409 and again.json()["error"]["code"] == "not_pending"
    ev = c.get(f"/reports/{rid}/events", headers=A).json()["items"]
    assert [e["event_type"] for e in ev] == ["created", "edited", "submitted", "approved"]            # exactly one decision
    assert ev[-1]["actor"] == "reviewer" and ev[-1]["comment"] == "looks right"


def test_decide_on_draft_or_unknown_version_refused(env):
    c, clock, aid, s = env
    rid, et = new_report(c, aid)
    assert approve(c, rid, 1).status_code == 409                                                      # draft
    assert approve(c, rid, 7).status_code == 404


def test_reject_then_export_refused_and_new_edit_requires_new_review(env):
    c, clock, aid, s = env
    rid = submitted(c, aid)
    rej = c.post(f"/reports/{rid}/decision", json={"version": 1, "decision": "reject", "comment": "evidence too thin"}, headers=R)
    assert rej.status_code == 200 and rej.json()["status"] == "rejected"
    ex = c.get(f"/reports/{rid}/export", headers=A)
    assert ex.status_code == 409 and ex.json()["error"]["code"] == "rejected"
    assert c.get(f"/reports/{rid}/export?version=1", headers=A).status_code == 409
    nv = edit(c, rid, c.get(f"/reports/{rid}/versions/1", headers=A).json()["etag"], {"summary": "addressed comments"})
    assert nv.status_code == 201 and nv.json()["status"] == "draft"
    assert c.get(f"/reports/{rid}/export", headers=A).status_code == 409                              # still not approved


def test_self_review_is_forbidden_even_if_identities_were_shared(env):
    c, clock, aid, s = env
    rid = submitted(c, aid)
    conn = connect(s.database_path)
    with pytest.raises(ReviewError) as ei:
        svc.decide(conn, rid, 1, "approve", "me", "analyst", T0, 24)       # actor == submitter
    assert ei.value.code == "self_review_forbidden"
    conn.close()


# ------------------------------------------------------------------ export gate
def test_export_refuses_unapproved_then_allows_approved_with_hash(env):
    c, clock, aid, s = env
    rid = submitted(c, aid)
    assert c.get(f"/reports/{rid}/export", headers=A).json()["error"]["code"] == "not_approved"
    approve(c, rid)
    ex = c.get(f"/reports/{rid}/export", headers=R)
    assert ex.status_code == 200
    out = ex.json()
    assert out["version"] == 1 and out["status"] == "approved" and out["approved_by"] == "reviewer"
    assert out["superseded"] is False and out["content_hash"] == content_hash(out["content"])
    assert out["content"]["diagnostics"] and out["content"]["remedies"] and out["approval_comment"] == "looks right"
    assert [e["event_type"] for e in c.get(f"/reports/{rid}/events", headers=A).json()["items"]][-1] == "exported"


def test_export_after_edit_is_stale_but_explicit_older_approved_version_still_exports(env):
    c, clock, aid, s = env
    rid = submitted(c, aid); approve(c, rid)
    et = c.get(f"/reports/{rid}/versions/1", headers=A).json()["etag"]
    nv = edit(c, rid, et, {"summary": "edited after approval"})
    assert nv.status_code == 201 and nv.json()["version"] == 2
    latest = c.get(f"/reports/{rid}/export", headers=A)
    assert latest.status_code == 409 and latest.json()["error"]["code"] == "stale"
    assert latest.json()["error"]["details"]["exportable_versions"] == [1]
    old = c.get(f"/reports/{rid}/export?version=1", headers=A)                                       # old approval, exact old version
    assert old.status_code == 200 and old.json()["superseded"] is True and old.json()["content"]["summary"] == "s"
    assert c.get(f"/reports/{rid}/export?version=2", headers=A).status_code == 409                   # the draft is not approved
    # old approval cannot be reused for the new content: v2 needs its own review
    assert approve(c, rid, 2).status_code == 409                                                       # v2 is a draft, not submitted


def test_change_after_approval_then_resubmit_needs_fresh_approval(env):
    c, clock, aid, s = env
    rid = submitted(c, aid); approve(c, rid)
    v1 = c.get(f"/reports/{rid}/versions/1", headers=A).json()
    v2 = edit(c, rid, v1["etag"], {"diagnostics": [diag(excerpt="Kasparro is not a widely recognized firm.", rid="x2")],
                                   "remedies": [remedy()]})
    assert v2.status_code == 201
    assert c.post(f"/reports/{rid}/submit", headers={**A, "If-Match": v2.headers["etag"]}).status_code == 200
    blocked = c.get(f"/reports/{rid}/export", headers=A).json()["error"]                              # pending v2 blocks latest export
    assert blocked["code"] == "stale" and blocked["details"]["exportable_versions"] == [1]
    assert approve(c, rid, 2, "v2 ok").status_code == 200
    ex = c.get(f"/reports/{rid}/export", headers=A).json()
    assert ex["version"] == 2 and ex["content"]["diagnostics"][0]["evidence"][0]["response_id"] == "x2"


# ------------------------------------------------------------------ expiry
def test_pending_review_expires_and_is_never_auto_approved(env):
    c, clock, aid, s = env
    rid = submitted(c, aid)
    clock.advance(hours=71)
    assert c.get(f"/reports/{rid}", headers=R).json()["latest"]["effective_status"] == "submitted"
    clock.advance(hours=2)                                                                              # past 72h
    assert c.get(f"/reports/{rid}", headers=R).json()["latest"]["effective_status"] == "expired"
    late = approve(c, rid)
    assert late.status_code == 409 and late.json()["error"]["code"] == "review_expired"
    assert c.get(f"/reports/{rid}/versions/1", headers=R).json()["status"] == "submitted"             # not silently approved
    assert c.get(f"/reports/{rid}/export", headers=A).json()["error"]["code"] == "review_expired"
    # recovery: analyst reopens (empty PATCH creates a new draft) and submits again
    reopened = edit(c, rid, c.get(f"/reports/{rid}/versions/1", headers=A).json()["etag"], {})
    assert reopened.status_code == 201 and reopened.json()["version"] == 2
    assert c.post(f"/reports/{rid}/submit", headers={**A, "If-Match": reopened.headers["etag"]}).status_code == 200
    assert approve(c, rid, 2).status_code == 200


def test_approval_expires_for_export(env):
    c, clock, aid, s = env
    rid = submitted(c, aid); approve(c, rid)
    clock.advance(hours=167)
    assert c.get(f"/reports/{rid}/export", headers=A).status_code == 200
    clock.advance(hours=2)
    ex = c.get(f"/reports/{rid}/export", headers=A)
    assert ex.status_code == 409 and ex.json()["error"]["code"] == "approval_expired"
    assert c.get(f"/reports/{rid}/export?version=1", headers=A).status_code == 409


def test_expiry_deadline_is_exact_boundary(env):
    c, clock, aid, s = env
    rid = submitted(c, aid)
    clock.advance(hours=72)                                  # exactly at expires_at: no longer decidable
    assert approve(c, rid).status_code == 409


# ------------------------------------------------------------------ restart persistence
def test_pending_review_and_approval_survive_restart(tmp_path):
    clock = Clock()
    s = settings(tmp_path)
    with TestClient(create_app(s, clock=clock)) as c1:
        ds = c1.post("/datasets", json=dataset(), headers=A).json()["dataset_id"]
        aid = c1.post("/analyses", json={"dataset_id": ds}, headers=A).json()["analysis_id"]
        assert c1.app.state.executor.wait_idle(60)
        pending = submitted(c1, aid)
        done = submitted(c1, aid); approve(c1, done)
        expires = c1.get(f"/reports/{pending}/versions/1", headers=A).json()["expires_at"]
    clock.advance(hours=1)
    with TestClient(create_app(s, clock=clock)) as c2:                       # the restart: same database file
        p = c2.get(f"/reports/{pending}/versions/1", headers=R).json()
        assert p["status"] == "submitted" and p["expires_at"] == expires and p["effective_status"] == "submitted"
        assert approve(c2, pending).status_code == 200                       # pending review still decidable
        assert c2.get(f"/reports/{done}/export", headers=A).status_code == 200   # approval still authorises export
    clock.advance(hours=200)
    with TestClient(create_app(s, clock=clock)) as c3:                       # expiry is enforced after restart too
        assert c3.get(f"/reports/{done}/export", headers=A).json()["error"]["code"] == "approval_expired"


# ------------------------------------------------------------------ concurrency
def test_concurrent_decisions_exactly_one_wins(env):
    c, clock, aid, s = env
    rid = submitted(c, aid)
    n = 8
    barrier, results = threading.Barrier(n), []

    def worker(i):
        conn = connect(s.database_path)
        try:
            barrier.wait()
            svc.decide(conn, rid, 1, "approve" if i % 2 else "reject", f"thread {i}", "reviewer", T0, 168)
            results.append("won")
        except ReviewError as e:
            results.append(e.code)
        finally:
            conn.close()

    ts = [threading.Thread(target=worker, args=(i,)) for i in range(n)]
    [t.start() for t in ts]; [t.join() for t in ts]
    assert results.count("won") == 1 and results.count("not_pending") == n - 1
    ev = c.get(f"/reports/{rid}/events", headers=A).json()["items"]
    assert len([e for e in ev if e["event_type"] in ("approved", "rejected")]) == 1


def test_concurrent_edits_with_same_etag_only_one_applies(env):
    c, clock, aid, s = env
    rid, et = new_report(c, aid)
    n, barrier, out = 6, threading.Barrier(6), []

    def worker(i):
        from app.report.schema import ReportPatch
        conn = connect(s.database_path)
        try:
            barrier.wait()
            svc.patch_report(conn, rid, (1, 0), ReportPatch(summary=f"writer {i}"), "analyst", T0)
            out.append("won")
        except ReviewError as e:
            out.append(e.code)
        finally:
            conn.close()

    ts = [threading.Thread(target=worker, args=(i,)) for i in range(n)]
    [t.start() for t in ts]; [t.join() for t in ts]
    assert out.count("won") == 1 and out.count("stale_edit") == n - 1
    assert c.get(f"/reports/{rid}", headers=A).json()["latest"]["revision"] == 1


def test_concurrent_submit_only_once(env):
    c, clock, aid, s = env
    rid, et = new_report(c, aid)
    r = edit(c, rid, et); assert r.status_code == 200
    n, barrier, out = 5, threading.Barrier(5), []

    def worker():
        conn = connect(s.database_path)
        try:
            barrier.wait()
            svc.submit_report(conn, rid, (1, 1), "analyst", T0, 72)
            out.append("won")
        except ReviewError as e:
            out.append(e.code)
        finally:
            conn.close()

    ts = [threading.Thread(target=worker) for _ in range(n)]
    [t.start() for t in ts]; [t.join() for t in ts]
    assert out.count("won") == 1
    ev = c.get(f"/reports/{rid}/events", headers=A).json()["items"]
    assert len([e for e in ev if e["event_type"] == "submitted"]) == 1


# ------------------------------------------------------------------ audit trail and listings
def test_audit_trail_records_actor_version_comment_time(env):
    c, clock, aid, s = env
    rid = submitted(c, aid)
    approve(c, rid, 1, "approved because evidence matches")
    ev = c.get(f"/reports/{rid}/events", headers=R).json()
    assert ev["total"] == 4
    last = [e for e in ev["items"] if e["event_type"] == "approved"][0]
    assert (last["actor"], last["version"], last["comment"]) == ("reviewer", 1, "approved because evidence matches") and last["at"]
    assert c.get(f"/reports/{rid}/events?limit=2", headers=R).json()["items"].__len__() == 2
    assert c.get(f"/reports/{rid}/events?limit=9999", headers=R).status_code == 422


def test_reports_listing_shows_effective_status_and_is_bounded(env):
    c, clock, aid, s = env
    rid = submitted(c, aid)
    clock.advance(hours=100)
    item = c.get("/reports", headers=R).json()["items"][0]
    assert item["report_id"] == rid and item["effective_status"] == "expired"
    assert c.get("/reports?limit=0", headers=R).status_code == 422


def test_unknown_report_404(env):
    c, clock, aid, s = env
    assert c.get("/reports/nope", headers=A).status_code == 404
    assert c.get("/reports/nope/export", headers=A).status_code == 404
