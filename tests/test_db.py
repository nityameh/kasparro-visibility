"""Schema and transaction tests. These prove mechanics/constraints, not model quality."""
import sqlite3

import pytest

from app.db.connection import connect, transaction
from app.db.migrate import MigrationError, init_db, open_db

NOW = "2026-12-10T00:00:00+00:00"


@pytest.fixture()
def conn(tmp_path):
    c = open_db(tmp_path / "t.db")
    yield c
    c.close()


def seed_response(c, dataset="d1", prompt="p1", response="r1"):
    c.execute(
        "INSERT OR IGNORE INTO datasets VALUES (?,?,?,?,?,?,?,?,?)",
        (dataset, "run", "Kasparro", 1, 1, 0, 0, "analyst", NOW),
    )
    c.execute("INSERT OR IGNORE INTO prompts VALUES (?,?,?,?,?)", (dataset, prompt, "run", "q?", "{}"))
    c.execute(
        "INSERT INTO responses (dataset_id,response_id,prompt_id,run_id,engine,answer_text,"
        "capture_status,settings_json,raw_json) VALUES (?,?,?,?,?,?,?,?,?)",
        (dataset, response, prompt, "run", "chatgpt", "text", "captured", "{}", "{}"),
    )


def insert_result(c, **over):
    row = dict(
        dataset_id="d1", response_id="r1", config_hash="cfg1", status="ok", execution_mode="stub",
        model=None, prompt_version="p1", scoring_version="s1", kasparro_status="mentioned",
        negative=0, score=20.0, failure_reason=None, created_at=NOW,
    )
    row.update(over)
    cols = ",".join(row)
    c.execute(f"INSERT INTO response_results ({cols}) VALUES ({','.join('?' * len(row))})", tuple(row.values()))


def test_init_creates_core_tables_and_is_idempotent(tmp_path):
    c = connect(tmp_path / "a.db")
    first = init_db(c)
    second = init_db(c)
    assert first == ["001_core.sql", "002_reports.sql"]
    assert second == []  # nothing re-applied
    tables = {r["name"] for r in c.execute("SELECT name FROM sqlite_master WHERE type='table'")}
    assert {"datasets", "prompts", "responses", "citations", "analysis_runs", "analysis_jobs",
            "response_results", "model_calls", "import_errors", "prompt_categories",
            "reports", "report_versions", "review_events"} <= tables


def test_pragmas(conn):
    assert conn.execute("PRAGMA foreign_keys").fetchone()[0] == 1
    assert conn.execute("PRAGMA journal_mode").fetchone()[0] == "wal"


def test_foreign_key_rejects_orphan_response(conn):
    with pytest.raises(sqlite3.IntegrityError):
        conn.execute(
            "INSERT INTO responses (dataset_id,response_id,prompt_id,run_id,engine,answer_text,"
            "capture_status,settings_json,raw_json) VALUES ('nope','r','p','run','chatgpt','t','captured','{}','{}')"
        )


def test_engine_enum_enforced(conn):
    seed_response(conn)
    with pytest.raises(sqlite3.IntegrityError):
        conn.execute("UPDATE responses SET engine='bing' WHERE response_id='r1'")


def test_failed_result_cannot_carry_a_score(conn):
    """A failure must never be representable as a successful 0-score observation."""
    seed_response(conn)
    with pytest.raises(sqlite3.IntegrityError):
        insert_result(conn, status="failed", score=0.0, kasparro_status=None, negative=None,
                      failure_reason="timeout")


def test_failed_result_requires_reason(conn):
    seed_response(conn)
    with pytest.raises(sqlite3.IntegrityError):
        insert_result(conn, status="failed", score=None, kasparro_status=None, negative=None,
                      failure_reason=None)


def test_valid_failed_and_ok_results_accepted(conn):
    seed_response(conn, response="r1")
    seed_response(conn, response="r2")
    insert_result(conn, response_id="r1")  # ok, score 20
    insert_result(conn, response_id="r2", status="failed", score=None, kasparro_status=None,
                  negative=None, failure_reason="timeout after 3 attempts")
    assert conn.execute("SELECT count(*) FROM response_results").fetchone()[0] == 2


def test_ok_result_requires_score(conn):
    seed_response(conn)
    with pytest.raises(sqlite3.IntegrityError):
        insert_result(conn, score=None)


def test_score_range_enforced(conn):
    seed_response(conn)
    with pytest.raises(sqlite3.IntegrityError):
        insert_result(conn, score=101.0)


def test_result_unique_per_response_and_config(conn):
    """Same response + same config cannot be stored twice (no duplicate completed work);
    a different config_hash is a legitimate recompute."""
    seed_response(conn)
    insert_result(conn, config_hash="cfgA")
    with pytest.raises(sqlite3.IntegrityError):
        insert_result(conn, config_hash="cfgA")
    insert_result(conn, config_hash="cfgB")


def test_analysis_unique_per_dataset_and_config(conn):
    seed_response(conn)
    q = ("INSERT INTO analysis_runs (analysis_id,dataset_id,config_hash,config_json,execution_mode,"
         "status,created_by,created_at) VALUES (?,?,?,?,?,?,?,?)")
    conn.execute(q, ("a1", "d1", "cfg", "{}", "stub", "queued", "analyst", NOW))
    with pytest.raises(sqlite3.IntegrityError):
        conn.execute(q, ("a2", "d1", "cfg", "{}", "stub", "queued", "analyst", NOW))


def test_failed_job_requires_reason(conn):
    seed_response(conn)
    conn.execute("INSERT INTO analysis_runs (analysis_id,dataset_id,config_hash,config_json,execution_mode,"
                 "status,created_by,created_at) VALUES ('a1','d1','c','{}','stub','queued','analyst',?)", (NOW,))
    with pytest.raises(sqlite3.IntegrityError):
        conn.execute("INSERT INTO analysis_jobs (analysis_id,dataset_id,response_id,status,updated_at)"
                     " VALUES ('a1','d1','r1','failed',?)", (NOW,))


def test_transaction_commits_and_rolls_back(conn):
    with transaction(conn):
        conn.execute("INSERT INTO datasets VALUES ('ok','run','K',0,0,0,0,'analyst',?)", (NOW,))
    with pytest.raises(ZeroDivisionError):
        with transaction(conn):
            conn.execute("INSERT INTO datasets VALUES ('gone','run','K',0,0,0,0,'analyst',?)", (NOW,))
            1 / 0
    ids = {r["dataset_id"] for r in conn.execute("SELECT dataset_id FROM datasets")}
    assert ids == {"ok"}


def test_nested_transaction_refused(conn):
    with transaction(conn):
        with pytest.raises(RuntimeError):
            with transaction(conn):
                pass


def test_failing_migration_rolls_back_completely(tmp_path):
    mig = tmp_path / "migs"
    mig.mkdir()
    (mig / "001_ok.sql").write_text("CREATE TABLE good (x INTEGER);")
    (mig / "002_bad.sql").write_text("CREATE TABLE half (x INTEGER); CREATE TABLE half (y INTEGER);")
    c = connect(tmp_path / "m.db")
    with pytest.raises(MigrationError):
        init_db(c, mig)
    tables = {r["name"] for r in c.execute("SELECT name FROM sqlite_master WHERE type='table'")}
    assert "good" in tables          # earlier, fully applied migration stays
    assert "half" not in tables      # failed migration left nothing behind
    applied = {r["name"] for r in c.execute("SELECT name FROM schema_migrations")}
    assert applied == {"001_ok.sql"}


def test_bad_migration_filename_rejected(tmp_path):
    mig = tmp_path / "migs"
    mig.mkdir()
    (mig / "schema.sql").write_text("SELECT 1;")
    with pytest.raises(MigrationError):
        init_db(connect(tmp_path / "x.db"), mig)
