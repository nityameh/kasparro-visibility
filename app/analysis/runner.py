"""Resumable analysis runner backed by the analysis_jobs table.

Model
* One run per (dataset, config_hash). Re-creating the same run returns the existing one (reuse);
  a changed config is a different hash and therefore a deliberate recompute.
* One job per response, so all responses are accounted for. Jobs move
  pending -> running -> done | failed | skipped.
* A worker CLAIMS a job (short write transaction, lease recorded), calls the model OUTSIDE any
  transaction, then FINISHES it (short write transaction). No lock is held during model calls.
* Crash recovery: on startup, jobs left `running` by a dead process are released (single-process
  assumption). Leases also expire, so a stuck worker's job is reclaimable. A worker that lost its
  lease cannot write (finish checks lease ownership), so late results are discarded, not doubled.
* Poison-pill guard: a job claimed MAX_CLAIMS times without finishing is failed with a reason
  instead of crash-looping forever.

Exactly-once limits (see decision note): the DB gives exactly-once *recording* of a result per
(response, config). It cannot give exactly-once *model execution*: a crash between the model
returning and the finish transaction re-runs that call on resume. For a hosted model that call
is billed twice; locally it only costs time. Every call is logged in model_calls so this is visible.
"""
from __future__ import annotations

import json
import sqlite3
import threading
import uuid
from datetime import datetime, timedelta, timezone
from typing import Callable

from app.db.connection import connect, transaction

from .pipeline import AnalysisConfig, Outcome, analyse_one
from .providers.base import LLMProvider

MAX_CLAIMS = 3
LEASE_SECONDS = 600


def _now() -> datetime:
    return datetime.now(timezone.utc)


def iso(dt: datetime) -> str:
    """Fixed-width UTC timestamp so string comparison equals time comparison."""
    return dt.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.%fZ")


# ---------------------------------------------------------------------------
# run creation / status
# ---------------------------------------------------------------------------

def create_analysis(conn: sqlite3.Connection, dataset_id: str, cfg: AnalysisConfig, actor: str,
                    now: Callable[[], datetime] = _now) -> tuple[str, bool]:
    """Return (analysis_id, created). Same dataset + same config returns the existing run."""
    h = cfg.hash()
    with transaction(conn):
        row = conn.execute("SELECT analysis_id FROM analysis_runs WHERE dataset_id=? AND config_hash=?",
                           (dataset_id, h)).fetchone()
        if row:
            return row["analysis_id"], False
        if not conn.execute("SELECT 1 FROM datasets WHERE dataset_id=?", (dataset_id,)).fetchone():
            raise LookupError(f"unknown dataset {dataset_id}")
        aid, ts = str(uuid.uuid4()), iso(now())
        conn.execute(
            "INSERT INTO analysis_runs (analysis_id,dataset_id,config_hash,config_json,execution_mode,status,"
            "created_by,created_at) VALUES (?,?,?,?,?,?,?,?)",
            (aid, dataset_id, h, json.dumps(cfg.as_dict(), sort_keys=True), cfg.execution_mode, "queued", actor, ts))
        conn.execute(
            "INSERT INTO analysis_jobs (analysis_id,dataset_id,response_id,status,updated_at) "
            "SELECT ?, dataset_id, response_id, 'pending', ? FROM responses WHERE dataset_id=?",
            (aid, ts, dataset_id))
    return aid, True


def analysis_status(conn: sqlite3.Connection, analysis_id: str) -> dict | None:
    run = conn.execute("SELECT * FROM analysis_runs WHERE analysis_id=?", (analysis_id,)).fetchone()
    if not run:
        return None
    counts = {r["status"]: r["n"] for r in conn.execute(
        "SELECT status, count(*) n FROM analysis_jobs WHERE analysis_id=? GROUP BY status", (analysis_id,))}
    eligible = sum(counts.values())
    done, failed, skipped = counts.get("done", 0), counts.get("failed", 0), counts.get("skipped", 0)
    in_flight = counts.get("pending", 0) + counts.get("running", 0)
    return {
        "analysis_id": analysis_id, "dataset_id": run["dataset_id"], "status": run["status"],
        "execution_mode": run["execution_mode"], "config_hash": run["config_hash"],
        "config": json.loads(run["config_json"]), "created_by": run["created_by"],
        "created_at": run["created_at"], "started_at": run["started_at"], "finished_at": run["finished_at"],
        "counts": {"eligible": eligible, "successful": done, "failed": failed, "skipped": skipped,
                   "pending": counts.get("pending", 0), "running": counts.get("running", 0)},
        "coverage": round(done / eligible, 4) if eligible else None,
        "note": ("model-quality results are unverified in replay/stub modes"
                 if run["execution_mode"] in ("replay", "stub") else None),
        "in_progress": in_flight > 0,
    }


# ---------------------------------------------------------------------------
# claiming / finishing
# ---------------------------------------------------------------------------

def recover_on_startup(conn: sqlite3.Connection, now: Callable[[], datetime] = _now) -> int:
    """Release jobs left 'running' by a dead process. Assumes ONE service process owns the database."""
    with transaction(conn):
        n = conn.execute(
            "UPDATE analysis_jobs SET status='pending', lease_owner=NULL, lease_expires_at=NULL, updated_at=? "
            "WHERE status='running'", (iso(now()),)).rowcount
        conn.execute("UPDATE analysis_runs SET status='queued' WHERE status='running'")
    return n


def _store_result(conn, dataset_id: str, response_id: str, cfg_hash: str, r: dict, ts: str) -> int:
    ev = lambda k: json.dumps(r[k], ensure_ascii=False) if k in r and r[k] is not None else None  # noqa: E731
    conn.execute(
        "INSERT INTO response_results (dataset_id,response_id,config_hash,status,execution_mode,model,"
        "prompt_version,scoring_version,kasparro_status,negative,recommendation_rank,competitors_json,"
        "own_domain_cited,components_json,score,score_coverage,flags_json,evidence_json,failure_reason,"
        "latency_ms,created_at) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?) "
        "ON CONFLICT(dataset_id,response_id,config_hash) DO UPDATE SET status=excluded.status,"
        "model=excluded.model,kasparro_status=excluded.kasparro_status,negative=excluded.negative,"
        "recommendation_rank=excluded.recommendation_rank,competitors_json=excluded.competitors_json,"
        "own_domain_cited=excluded.own_domain_cited,components_json=excluded.components_json,"
        "score=excluded.score,score_coverage=excluded.score_coverage,flags_json=excluded.flags_json,"
        "evidence_json=excluded.evidence_json,failure_reason=excluded.failure_reason,"
        "latency_ms=excluded.latency_ms,created_at=excluded.created_at "
        "WHERE response_results.status != 'ok'",   # a completed (ok) result is never overwritten
        (dataset_id, response_id, cfg_hash, r["status"], r["execution_mode"], r.get("model"), r["prompt_version"],
         r["scoring_version"], r.get("kasparro_status"), r.get("negative"), r.get("recommendation_rank"),
         ev("competitors"), r.get("own_domain_cited"), ev("components"), r.get("score"), r.get("score_coverage"),
         ev("flags"), ev("evidence"), r.get("failure_reason"), r.get("latency_ms"), ts))
    return conn.execute("SELECT result_id FROM response_results WHERE dataset_id=? AND response_id=? AND config_hash=?",
                        (dataset_id, response_id, cfg_hash)).fetchone()["result_id"]


def claim_next(conn: sqlite3.Connection, analysis_id: str, worker: str, cfg: AnalysisConfig,
               lease_s: int = LEASE_SECONDS, now: Callable[[], datetime] = _now) -> str | None:
    """Claim one runnable job; returns its response_id, or None when nothing is claimable."""
    while True:
        with transaction(conn):
            t = now()
            row = conn.execute(
                "SELECT j.response_id, j.attempts, j.dataset_id FROM analysis_jobs j WHERE j.analysis_id=? AND "
                "(j.status='pending' OR (j.status='running' AND j.lease_expires_at < ?)) "
                "ORDER BY j.response_id LIMIT 1", (analysis_id, iso(t))).fetchone()
            if row is None:
                return None
            if row["attempts"] >= MAX_CLAIMS:        # poison pill: quarantine, then look for the next job
                reason = f"processing abandoned after {row['attempts']} claims without completing (possible crash loop)"
                _store_result(conn, row["dataset_id"], row["response_id"], cfg.hash(),
                              {"status": "failed", "execution_mode": cfg.execution_mode, "model": cfg.model,
                               "prompt_version": cfg.prompt_version, "scoring_version": cfg.scoring_version,
                               "failure_reason": reason}, iso(t))
                conn.execute("UPDATE analysis_jobs SET status='failed', reason=?, lease_owner=NULL, "
                             "lease_expires_at=NULL, updated_at=? WHERE analysis_id=? AND response_id=?",
                             (reason, iso(t), analysis_id, row["response_id"]))
                continue
            conn.execute(
                "UPDATE analysis_jobs SET status='running', attempts=attempts+1, lease_owner=?, lease_expires_at=?, "
                "updated_at=? WHERE analysis_id=? AND response_id=?",
                (worker, iso(t + timedelta(seconds=lease_s)), iso(t), analysis_id, row["response_id"]))
            conn.execute("UPDATE analysis_runs SET status='running', started_at=COALESCE(started_at, ?) "
                         "WHERE analysis_id=? AND status IN ('queued','running')", (iso(t), analysis_id))
            return row["response_id"]


def finish_job(conn: sqlite3.Connection, analysis_id: str, dataset_id: str, response_id: str, worker: str,
               cfg: AnalysisConfig, outcome: Outcome, now: Callable[[], datetime] = _now) -> bool:
    """Persist result + model-call trace + job state atomically. False if the lease was lost."""
    r = outcome.result
    job_status = {"ok": "done", "failed": "failed", "skipped": "skipped"}[r["status"]]
    with transaction(conn):
        t = iso(now())
        held = conn.execute("SELECT 1 FROM analysis_jobs WHERE analysis_id=? AND response_id=? AND lease_owner=? "
                            "AND status='running'", (analysis_id, response_id, worker)).fetchone()
        if not held:
            return False                      # someone else owns it now: discard, never double-write
        _store_result(conn, dataset_id, response_id, cfg.hash(), r, t)
        conn.executemany(
            "INSERT INTO model_calls (analysis_id,dataset_id,response_id,attempt,execution_mode,model,outcome,"
            "error_detail,output_chars,latency_ms,started_at) VALUES (?,?,?,?,?,?,?,?,?,?,?)",
            [(analysis_id, dataset_id, response_id, a.attempt, cfg.execution_mode, r.get("model"), a.outcome,
              a.error_detail, a.output_chars, a.latency_ms, a.started_at) for a in outcome.attempts])
        conn.execute("UPDATE analysis_jobs SET status=?, reason=?, lease_owner=NULL, lease_expires_at=NULL, "
                     "updated_at=? WHERE analysis_id=? AND response_id=?",
                     (job_status, r.get("failure_reason") if job_status != "done" else None, t, analysis_id, response_id))
        left = conn.execute("SELECT count(*) n FROM analysis_jobs WHERE analysis_id=? AND status IN "
                            "('pending','running')", (analysis_id,)).fetchone()["n"]
        if left == 0:
            conn.execute("UPDATE analysis_runs SET status='completed', finished_at=? WHERE analysis_id=?",
                         (t, analysis_id))
    return True


def retry_failed(conn: sqlite3.Connection, analysis_id: str, now: Callable[[], datetime] = _now) -> int:
    """Re-queue failed jobs (not skipped ones). Completed results are untouched. Idempotent."""
    with transaction(conn):
        run = conn.execute("SELECT dataset_id, config_hash FROM analysis_runs WHERE analysis_id=?",
                           (analysis_id,)).fetchone()
        if not run:
            raise LookupError(f"unknown analysis {analysis_id}")
        ids = [r["response_id"] for r in conn.execute(
            "SELECT response_id FROM analysis_jobs WHERE analysis_id=? AND status='failed'", (analysis_id,))]
        for rid in ids:
            conn.execute("DELETE FROM response_results WHERE dataset_id=? AND response_id=? AND config_hash=? "
                         "AND status='failed'", (run["dataset_id"], rid, run["config_hash"]))
        conn.executemany("UPDATE analysis_jobs SET status='pending', attempts=0, reason=NULL, updated_at=? "
                         "WHERE analysis_id=? AND response_id=?", [(iso(now()), analysis_id, rid) for rid in ids])
        if ids:
            conn.execute("UPDATE analysis_runs SET status='queued', finished_at=NULL WHERE analysis_id=?", (analysis_id,))
    return len(ids)


# ---------------------------------------------------------------------------
# worker loop
# ---------------------------------------------------------------------------

def _load_inputs(conn, dataset_id: str, response_id: str) -> tuple[dict, str, list[dict]]:
    resp = conn.execute("SELECT * FROM responses WHERE dataset_id=? AND response_id=?", (dataset_id, response_id)).fetchone()
    q = conn.execute("SELECT text FROM prompts WHERE dataset_id=? AND prompt_id=?", (dataset_id, resp["prompt_id"])).fetchone()
    cits = [dict(c) for c in conn.execute(
        "SELECT url, domain, citation_type, position FROM citations WHERE dataset_id=? AND response_id=?",
        (dataset_id, response_id))]
    return dict(resp), q["text"], cits


def run_analysis(db_path: str, analysis_id: str, provider: LLMProvider, cfg: AnalysisConfig, *,
                 max_retries: int, timeout_s: float, max_output_tokens: int,
                 worker: str | None = None, stop: threading.Event | None = None,
                 max_jobs: int | None = None, sleep=None) -> dict:
    """Process claimable jobs until none remain (or stop/max_jobs). Opens its own connection."""
    worker = worker or f"worker-{uuid.uuid4().hex[:8]}"
    conn = connect(db_path)
    processed = lost = 0
    try:
        ds = conn.execute("SELECT dataset_id FROM analysis_runs WHERE analysis_id=?", (analysis_id,)).fetchone()
        if not ds:
            raise LookupError(f"unknown analysis {analysis_id}")
        dataset_id = ds["dataset_id"]
        while not (stop and stop.is_set()) and (max_jobs is None or processed < max_jobs):
            rid = claim_next(conn, analysis_id, worker, cfg)
            if rid is None:
                break
            resp, question, cits = _load_inputs(conn, dataset_id, rid)
            outcome = analyse_one(resp, question, cits, provider, cfg, max_retries=max_retries,
                                  timeout_s=timeout_s, max_output_tokens=max_output_tokens, sleep=sleep)
            if finish_job(conn, analysis_id, dataset_id, rid, worker, cfg, outcome):
                processed += 1
            else:
                lost += 1
        return {"processed": processed, "lost_lease": lost}
    finally:
        conn.close()
