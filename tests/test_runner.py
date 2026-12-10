"""Runner tests: idempotency, restart/resume, retry, lease handling, partial failure, trace.
Scripted providers only; verifies mechanics, not model quality."""
import json
import sqlite3
from datetime import datetime, timedelta, timezone

import pytest

from app.analysis.pipeline import AnalysisConfig
from app.analysis.providers.base import LLMProvider, LLMRequest, LLMResponse, ProviderError
from app.analysis.providers.stub import StubProvider
from app.analysis.runner import (MAX_CLAIMS, analysis_status, claim_next, create_analysis, finish_job, iso,
                                 recover_on_startup, retry_failed, run_analysis)
from app.analysis.pipeline import Outcome
from app.db.connection import connect
from app.db.migrate import open_db
from app.ingest.importer import import_dataset, parse_records

RUN = "r1"
KW = dict(max_retries=0, timeout_s=5, max_output_tokens=100, sleep=lambda s: None)
CFG = AnalysisConfig("stub", "rule-baseline-v1")


def dataset(n=6):
    prompts = [{"prompt_id": "p1", "run_id": RUN, "text": "what tools?"}]
    texts = ["Kasparro is a good option.", "Profound is popular.", "Kasparro is not a widely recognized firm.",
             "Nothing here.", "I recommend Kasparro.", "Semrush works."]
    responses = [{"response_id": f"r{i}", "run_id": RUN, "prompt_id": "p1", "engine": "chatgpt",
                  "answer_text": texts[i % 6], "capture_status": "captured"} for i in range(n)]
    cits = [{"citation_id": "c0", "response_id": "r0", "prompt_id": "p1", "engine": "chatgpt", "order": 1,
             "citation_type": "sources_panel", "url": "https://kasparro.com/x"}]
    return {"prompts": prompts, "responses": responses, "citations": cits}


@pytest.fixture()
def env(tmp_path):
    path = str(tmp_path / "t.db")
    conn = open_db(path)
    ds = import_dataset(conn, parse_records(dataset()), "analyst").dataset_id
    yield path, conn, ds
    conn.close()


class Counting(LLMProvider):
    mode = "stub"; model = "rule-baseline-v1"
    def __init__(self, inner=None, boom_on=None, fail_ids=()):
        self.inner, self.calls, self.boom_on, self.fail_ids = inner or StubProvider(), 0, boom_on, set(fail_ids)
    def complete(self, req: LLMRequest) -> LLMResponse:
        self.calls += 1
        if self.boom_on and self.calls == self.boom_on:
            raise KeyboardInterrupt("simulated process kill")     # BaseException: bypasses job-level handling
        if any(f in req.payload["answer_text"] for f in self.fail_ids):
            raise ProviderError("timeout", "scripted", True)
        return self.inner.complete(req)


def n(conn, sql, *a):
    return conn.execute(sql, a).fetchone()[0]


def test_every_response_is_accounted_for(env):
    path, conn, ds = env
    aid, created = create_analysis(conn, ds, CFG, "analyst")
    assert created and n(conn, "SELECT count(*) FROM analysis_jobs WHERE analysis_id=?", aid) == 6
    run_analysis(path, aid, Counting(), CFG, **KW)
    st = analysis_status(conn, aid)
    assert st["status"] == "completed" and st["counts"]["successful"] == 6 and st["coverage"] == 1.0
    assert n(conn, "SELECT count(*) FROM response_results WHERE status='ok'") == 6
    assert "unverified" in st["note"]                      # stub/replay results are labelled as such


def test_same_config_is_reused_not_recomputed(env):
    path, conn, ds = env
    a1, c1 = create_analysis(conn, ds, CFG, "analyst")
    p = Counting(); run_analysis(path, a1, p, CFG, **KW)
    a2, c2 = create_analysis(conn, ds, CFG, "analyst")
    assert (a2, c2) == (a1, False)
    run_analysis(path, a2, p, CFG, **KW)
    assert p.calls == 6 and n(conn, "SELECT count(*) FROM response_results") == 6   # no duplicate work


def test_changed_config_is_a_deliberate_recompute(env):
    path, conn, ds = env
    a1, _ = create_analysis(conn, ds, CFG, "analyst"); run_analysis(path, a1, Counting(), CFG, **KW)
    cfg2 = AnalysisConfig("stub", "rule-baseline-v1", scoring_version="scoring_v2")
    a2, created = create_analysis(conn, ds, cfg2, "analyst")
    assert created and a2 != a1
    run_analysis(path, a2, Counting(), cfg2, **KW)
    assert n(conn, "SELECT count(*) FROM response_results") == 12                   # both versions kept, distinguishable
    assert n(conn, "SELECT count(DISTINCT config_hash) FROM response_results") == 2


def test_restart_resumes_without_redoing_completed_work(env):
    path, conn, ds = env
    aid, _ = create_analysis(conn, ds, CFG, "analyst")
    p1 = Counting(boom_on=4)                                     # "kill" the process during the 4th job
    with pytest.raises(KeyboardInterrupt):
        run_analysis(path, aid, p1, CFG, **KW)
    assert n(conn, "SELECT count(*) FROM analysis_jobs WHERE analysis_id=? AND status='done'", aid) == 3
    assert n(conn, "SELECT count(*) FROM analysis_jobs WHERE analysis_id=? AND status='running'", aid) == 1
    # --- new process ---
    conn2 = connect(path)
    assert recover_on_startup(conn2) == 1
    p2 = Counting()
    run_analysis(path, aid, p2, CFG, **KW)
    assert p2.calls == 3                                         # only the 3 unfinished jobs ran (not all 6)
    assert analysis_status(conn2, aid)["counts"]["successful"] == 6
    assert n(conn2, "SELECT count(*) FROM response_results") == 6     # no duplicates
    conn2.close()


def test_expired_lease_is_reclaimed_and_late_worker_cannot_write(env):
    path, conn, ds = env
    aid, _ = create_analysis(conn, ds, CFG, "analyst")
    t0 = datetime.now(timezone.utc)
    rid = claim_next(conn, aid, "slow-worker", CFG, lease_s=60, now=lambda: t0)
    # lease still valid: another worker must not take the same job
    other = claim_next(conn, aid, "w2", CFG, now=lambda: t0 + timedelta(seconds=10))
    assert other != rid
    # after expiry it is reclaimable
    again = claim_next(conn, aid, "w3", CFG, now=lambda: t0 + timedelta(seconds=120))
    assert again == rid
    # the slow worker finally returns: its write is discarded
    resp = conn.execute("SELECT * FROM responses WHERE response_id=?", (rid,)).fetchone()
    from app.analysis.pipeline import analyse_one
    late = analyse_one(dict(resp), "q", [], StubProvider(), CFG, **KW)
    assert finish_job(conn, aid, ds, rid, "slow-worker", CFG, late) is False
    assert n(conn, "SELECT count(*) FROM response_results WHERE response_id=?", rid) == 0
    assert finish_job(conn, aid, ds, rid, "w3", CFG, late) is True


def test_partial_failure_keeps_valid_results_and_failures_are_visible(env):
    path, conn, ds = env
    aid, _ = create_analysis(conn, ds, CFG, "analyst")
    run_analysis(path, aid, Counting(fail_ids=["Profound"]), CFG, **KW)
    st = analysis_status(conn, aid)
    assert st["counts"]["successful"] == 5 and st["counts"]["failed"] == 1 and st["status"] == "completed"
    assert st["coverage"] == round(5 / 6, 4)
    bad = conn.execute("SELECT * FROM response_results WHERE status='failed'").fetchone()
    assert bad["score"] is None and "timeout" in bad["failure_reason"]          # failure is not a zero


def test_retry_failed_requeues_only_failures_and_is_idempotent(env):
    path, conn, ds = env
    aid, _ = create_analysis(conn, ds, CFG, "analyst")
    run_analysis(path, aid, Counting(fail_ids=["Profound"]), CFG, **KW)
    assert retry_failed(conn, aid) == 1
    assert retry_failed(conn, aid) == 0          # idempotent: nothing left in 'failed'
    p = Counting(); run_analysis(path, aid, p, CFG, **KW)
    assert p.calls == 1                                                          # only the failed one reran
    st = analysis_status(conn, aid)
    assert st["counts"]["successful"] == 6 and st["counts"]["failed"] == 0
    assert n(conn, "SELECT count(*) FROM response_results") == 6


def test_poison_pill_job_is_quarantined_not_looped_forever(env):
    path, conn, ds = env
    aid, _ = create_analysis(conn, ds, CFG, "analyst")
    conn.execute("UPDATE analysis_jobs SET attempts=?, status='running', lease_owner='dead', lease_expires_at='2000-01-01T00:00:00.000000Z' "
                 "WHERE analysis_id=? AND response_id='r0'", (MAX_CLAIMS, aid))
    run_analysis(path, aid, Counting(), CFG, **KW)
    row = conn.execute("SELECT status, reason FROM analysis_jobs WHERE analysis_id=? AND response_id='r0'", (aid,)).fetchone()
    assert row["status"] == "failed" and "crash loop" in row["reason"]
    assert analysis_status(conn, aid)["counts"]["successful"] == 5
    assert n(conn, "SELECT count(*) FROM response_results WHERE response_id='r0' AND status='failed' AND score IS NULL") == 1


def test_completed_result_is_never_overwritten(env):
    path, conn, ds = env
    aid, _ = create_analysis(conn, ds, CFG, "analyst"); run_analysis(path, aid, Counting(), CFG, **KW)
    before = conn.execute("SELECT score, created_at FROM response_results WHERE response_id='r0'").fetchone()
    failed = Outcome({"status": "failed", "execution_mode": "stub", "model": "m", "prompt_version": "p",
                      "scoring_version": "s", "failure_reason": "late failure"}, [])
    conn.execute("UPDATE analysis_jobs SET status='running', lease_owner='w' WHERE response_id='r0'")
    finish_job(conn, aid, ds, "r0", "w", CFG, failed)
    after = conn.execute("SELECT status, score, created_at FROM response_results WHERE response_id='r0'").fetchone()
    assert after["status"] == "ok" and after["score"] == before["score"] and after["created_at"] == before["created_at"]


def test_model_calls_are_traced_with_mode_and_outcome(env):
    path, conn, ds = env
    aid, _ = create_analysis(conn, ds, CFG, "analyst")
    run_analysis(path, aid, Counting(fail_ids=["Profound"]), CFG, **KW)
    rows = conn.execute("SELECT outcome, execution_mode FROM model_calls WHERE analysis_id=?", (aid,)).fetchall()
    assert len(rows) == 6 and {r["execution_mode"] for r in rows} == {"stub"}
    assert sorted(r["outcome"] for r in rows).count("timeout") == 1


def test_unknown_dataset_rejected(env):
    path, conn, ds = env
    with pytest.raises(LookupError):
        create_analysis(conn, "nope", CFG, "analyst")
