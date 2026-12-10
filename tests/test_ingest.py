"""Ingest tests: validation, partial failure, duplicate import, provenance fidelity."""
import json
from pathlib import Path

import pytest

from app.db.migrate import open_db
from app.ingest.importer import ImportRejected, import_dataset, parse_records, read_pack_dir

PACK = Path(__file__).resolve().parents[2] / "Kasparro_AI_Engineer_Experienced"
RUN = "run-1"


def P(i, text="what is kasparro?"):
    return {"prompt_id": f"p{i}", "run_id": RUN, "text": text}


def R(i, p=1, engine="chatgpt", **kw):
    r = {"response_id": f"r{i}", "run_id": RUN, "prompt_id": f"p{p}", "engine": engine,
         "answer_text": "Kasparro is an option.", "answer_markdown": None, "capture_status": "captured",
         "model_version": None, "settings": {"force_web_search": None, "country": "India"}}
    r.update(kw)
    return r


def C(i, resp=1, p=1, engine="chatgpt", **kw):
    c = {"citation_id": f"c{i}", "response_id": f"r{resp}", "prompt_id": f"p{p}", "engine": engine,
         "order": i, "citation_type": "sources_panel", "url": f"https://x.com/{i}#frag?utm=1"}
    c.update(kw)
    return c


def good():
    return {"prompts": [P(1), P(2)], "responses": [R(1, 1), R(2, 2, "gemini")],
            "citations": [C(1, 1, 1), C(2, 2, 2, "gemini")]}


@pytest.fixture()
def conn(tmp_path):
    c = open_db(tmp_path / "t.db")
    yield c
    c.close()


def count(conn, table):
    return conn.execute(f"SELECT count(*) FROM {table}").fetchone()[0]


def test_clean_import(conn):
    res = import_dataset(conn, parse_records(good()), "analyst")
    assert res.created and (res.prompt_count, res.response_count, res.citation_count, res.error_count) == (2, 2, 2, 0)
    assert count(conn, "responses") == 2


def test_duplicate_import_is_idempotent(conn):
    first = import_dataset(conn, parse_records(good()), "analyst")
    second = import_dataset(conn, parse_records(good()), "analyst")
    assert second.dataset_id == first.dataset_id and second.created is False
    assert (count(conn, "datasets"), count(conn, "prompts"), count(conn, "responses"), count(conn, "citations")) == (1, 2, 2, 2)


def test_changed_content_is_a_new_dataset(conn):
    a = import_dataset(conn, parse_records(good()), "analyst")
    d = good(); d["responses"][0]["answer_text"] = "different"
    b = import_dataset(conn, parse_records(d), "analyst")
    assert a.dataset_id != b.dataset_id and count(conn, "datasets") == 2


def test_partial_failure_keeps_valid_rows_and_reports_each_error(conn):
    raw = {
        "prompts": [(1, json.dumps(P(1))), (2, "{not json"), (3, json.dumps({"prompt_id": "p9", "run_id": RUN}))],
        "responses": [(1, json.dumps(R(1, 1))),
                      (2, json.dumps(R(2, 1, engine="bing"))),            # bad enum
                      (3, json.dumps(R(3, 1, answer_text=""))),           # empty answer
                      (4, json.dumps(R(4, 77))),                          # unknown prompt
                      (5, json.dumps(R(1, 1)))],                          # duplicate id
        "citations": [(1, json.dumps(C(1, 1, 1))),
                      (2, json.dumps(C(2, 55, 1))),                       # orphan response
                      (3, json.dumps(C(3, 1, 1, order=0)))],              # bad order
    }
    res = import_dataset(conn, parse_records(raw), "analyst")
    assert (res.prompt_count, res.response_count, res.citation_count) == (1, 1, 1)
    assert res.error_count == 8 == len(res.errors)
    reasons = " | ".join(e["reason"] for e in res.errors)
    for needle in ("invalid JSON", "text: Field required", "engine", "answer_text", "unknown prompt_id",
                   "duplicate response_id", "unknown response_id", "order"):
        assert needle in reasons, needle
    assert next(e for e in res.errors if "invalid JSON" in e["reason"])["line"] == 2
    assert count(conn, "import_errors") == 8


def test_nothing_valid_is_rejected_and_stores_nothing(conn):
    with pytest.raises(ImportRejected) as ei:
        import_dataset(conn, parse_records({"prompts": [(1, "garbage")], "responses": [], "citations": []}), "analyst")
    assert ei.value.errors
    assert count(conn, "datasets") == 0


def test_run_id_mismatch_is_rejected_per_record(conn):
    d = good(); d["responses"][1]["run_id"] = "other-run"
    res = import_dataset(conn, parse_records(d), "analyst")
    assert res.response_count == 1 and any("run_id" in e["reason"] for e in res.errors)


def test_citation_must_match_its_response(conn):
    d = good(); d["citations"][0]["engine"] = "gemini"   # response r1 is chatgpt
    res = import_dataset(conn, parse_records(d), "analyst")
    assert res.citation_count == 1 and any("do not match" in e["reason"] for e in res.errors)


def test_unknown_metadata_stays_unknown_and_raw_is_verbatim(conn):
    d = good(); d["responses"][0]["extra_field"] = "kept"
    res = import_dataset(conn, parse_records(d), "analyst")
    row = conn.execute("SELECT * FROM responses WHERE response_id='r1'").fetchone()
    assert row["model_version"] is None                                   # not invented
    assert json.loads(row["settings_json"])["force_web_search"] is None   # null != false
    assert json.loads(row["raw_json"])["extra_field"] == "kept"
    cit = conn.execute("SELECT url, publication_date FROM citations WHERE citation_id='c1'").fetchone()
    assert cit["url"] == "https://x.com/1#frag?utm=1" and cit["publication_date"] is None  # fragments/params kept


def test_non_captured_status_is_stored_not_dropped(conn):
    d = good(); d["responses"][0]["capture_status"] = "failed_capture"
    res = import_dataset(conn, parse_records(d), "analyst")
    assert res.response_count == 2  # analysis will skip it with a reason; import keeps it visible


def test_oversize_line_reported_not_fatal(conn):
    big = json.dumps(R(9, 1, answer_text="x" * 300_000))
    raw = {"prompts": [(1, json.dumps(P(1)))], "responses": [(1, json.dumps(R(1, 1))), (2, big)], "citations": []}
    res = import_dataset(conn, parse_records(raw), "analyst")
    assert res.response_count == 1 and any("exceeds" in e["reason"] for e in res.errors)


def test_error_storage_is_bounded(conn):
    raw = {"prompts": [(1, json.dumps(P(1)))],
           "responses": [(i, "{bad") for i in range(1, 801)], "citations": []}
    res = import_dataset(conn, parse_records(raw), "analyst")
    assert res.error_count == 800 and len(res.errors) == 500   # total is honest, stored list is capped


@pytest.mark.skipif(not PACK.is_dir(), reason="supplied pack not present")
def test_real_pack_imports_completely_and_idempotently(conn):
    res = import_dataset(conn, parse_records(read_pack_dir(PACK)), "analyst")
    assert (res.prompt_count, res.response_count, res.citation_count, res.error_count) == (50, 150, 2439, 0)
    again = import_dataset(conn, parse_records(read_pack_dir(PACK)), "analyst")
    assert again.dataset_id == res.dataset_id and not again.created
    assert count(conn, "responses") == 150 and count(conn, "citations") == 2439
    # model_version unknowns survive intact
    assert conn.execute("SELECT count(*) FROM responses WHERE model_version IS NULL").fetchone()[0] == 55
