"""API tests: auth/permissions, validation, idempotent import, async analysis lifecycle, restart resume,
pagination, structured errors. Stub provider: verifies mechanics, not model quality."""
import json
from dataclasses import replace
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app.analysis.pipeline import AnalysisConfig
from app.analysis.providers.stub import StubProvider
from app.analysis.runner import create_analysis, run_analysis
from app.config import load_settings
from app.db.connection import connect
from app.main import create_app

A = {"Authorization": "Bearer tok-analyst"}
R = {"Authorization": "Bearer tok-reviewer"}
PACK = Path(__file__).resolve().parents[2] / "Kasparro_AI_Engineer_Experienced"


def settings(tmp_path, **over):
    base = replace(load_settings(tmp_path / "none.env"), database_path=str(tmp_path / "api.db"),
                   analyst_token="tok-analyst", reviewer_token="tok-reviewer", llm_mode="stub",
                   pack_dir=str(PACK), replay_path=str(tmp_path / "rec.jsonl"))
    return replace(base, **over)


@pytest.fixture()
def client(tmp_path):
    with TestClient(create_app(settings(tmp_path))) as c:
        yield c


def inline(n=4):
    texts = ["Kasparro is a good option.", "Profound is popular.", "Kasparro is not a widely recognized firm.", "Nothing."]
    return {"source": "inline", "prompts": [{"prompt_id": "p1", "run_id": "r", "text": "q"}],
            "responses": [{"response_id": f"x{i}", "run_id": "r", "prompt_id": "p1", "engine": ["chatgpt", "gemini", "aimode"][i % 3],
                           "answer_text": texts[i % 4], "capture_status": "captured"} for i in range(n)],
            "citations": []}


def wait(client):
    assert client.app.state.executor.wait_idle(60)


# ------------------------------------------------------------- auth
def test_auth_required_and_roles_enforced(client):
    assert client.post("/datasets", json=inline()).status_code == 401
    assert client.post("/datasets", json=inline(), headers={"Authorization": "Bearer nope"}).status_code == 401
    assert client.post("/datasets", json=inline(), headers={"Authorization": "Basic abc"}).status_code == 401
    r = client.post("/datasets", json=inline(), headers=R)               # reviewer may not import
    assert r.status_code == 403 and r.json()["error"]["code"] == "forbidden"
    assert client.get("/datasets", headers=R).status_code == 200          # but may read


def test_caller_supplied_role_or_actor_is_ignored(client):
    """Role claims in headers, query or body must not grant anything."""
    h = {**R, "X-Role": "analyst", "X-Actor": "analyst", "X-User": "analyst"}
    assert client.post("/datasets?role=analyst&actor=analyst", json=inline(), headers=h).status_code == 403
    body = {**inline(), "role": "analyst"}
    r = client.post("/datasets", json=body, headers=A)                    # unknown body fields are rejected
    assert r.status_code == 422


def test_identical_tokens_refuse_to_start(tmp_path):
    with pytest.raises(RuntimeError):
        create_app(settings(tmp_path, analyst_token="same", reviewer_token="same"))


def test_unset_tokens_fail_closed(tmp_path):
    with TestClient(create_app(settings(tmp_path, analyst_token="", reviewer_token=""))) as c:
        assert c.post("/datasets", json=inline(), headers={"Authorization": "Bearer "}).status_code == 401
        assert c.post("/datasets", json=inline(), headers={"Authorization": "Bearer x"}).status_code == 401


# ------------------------------------------------------------- datasets
def test_import_is_idempotent_201_then_200(client):
    r1 = client.post("/datasets", json=inline(), headers=A)
    r2 = client.post("/datasets", json=inline(), headers=A)
    assert (r1.status_code, r2.status_code) == (201, 200)
    assert r1.json()["dataset_id"] == r2.json()["dataset_id"] and r2.json()["created"] is False
    assert client.get("/datasets", headers=A).json()["total"] == 1


def test_partial_import_reports_errors_but_keeps_valid(client):
    d = inline(); d["responses"].append({"response_id": "bad", "run_id": "r", "prompt_id": "p1", "engine": "bing",
                                         "answer_text": "x", "capture_status": "captured"})
    r = client.post("/datasets", json=d, headers=A)
    assert r.status_code == 201 and r.json()["response_count"] == 4 and r.json()["error_count"] == 1
    assert "engine" in r.json()["errors"][0]["reason"]


def test_nothing_valid_is_422_structured_error(client):
    r = client.post("/datasets", json={"source": "inline", "prompts": [], "responses": [], "citations": []}, headers=A)
    assert r.status_code == 422 and r.json()["error"]["code"] == "import_rejected"


def test_validation_error_shape(client):
    r = client.post("/analyses", json={"dataset_id": ""}, headers=A)
    assert r.status_code == 422 and r.json()["error"]["code"] == "validation_error"
    assert client.post("/analyses", json={"dataset_id": "x", "mode": "gpt-9"}, headers=A).status_code == 422


def test_unknown_resources_404(client):
    assert client.get("/analyses/nope", headers=A).status_code == 404
    assert client.get("/datasets/nope", headers=A).status_code == 404
    assert client.post("/analyses", json={"dataset_id": "nope"}, headers=A).json()["error"]["code"] == "not_found"


# ------------------------------------------------------------- analyses
def run_inline(client, n=4):
    ds = client.post("/datasets", json=inline(n), headers=A).json()["dataset_id"]
    r = client.post("/analyses", json={"dataset_id": ds}, headers=A)
    assert r.status_code == 202, r.text
    wait(client)
    return ds, r.json()["analysis_id"]


def test_analysis_lifecycle_counts_and_labels(client):
    ds, aid = run_inline(client)
    st = client.get(f"/analyses/{aid}", headers=R).json()
    assert st["status"] == "completed" and st["counts"]["eligible"] == 4 and st["counts"]["successful"] == 4
    assert st["execution_mode"] == "stub" and "unverified" in st["note"] and st["coverage"] == 1.0
    res = client.get(f"/analyses/{aid}/results", headers=R).json()
    assert res["total"] == 4 and all(i["execution_mode"] == "stub" and i["status"] == "ok" for i in res["items"])
    assert any(i["kasparro_status"] == "recommended" for i in res["items"])


def test_repost_same_analysis_is_reused_200(client):
    ds, aid = run_inline(client)
    r = client.post("/analyses", json={"dataset_id": ds}, headers=A)
    assert r.status_code == 200 and r.json()["analysis_id"] == aid and r.json()["reused"] is True
    assert client.get("/analyses", headers=A).json()["total"] == 1


def test_results_pagination_filter_and_bounds(client):
    ds, aid = run_inline(client, n=6)
    p1 = client.get(f"/analyses/{aid}/results?limit=4&offset=0", headers=A).json()
    p2 = client.get(f"/analyses/{aid}/results?limit=4&offset=4", headers=A).json()
    assert (len(p1["items"]), len(p2["items"]), p1["total"]) == (4, 2, 6)
    assert {i["response_id"] for i in p1["items"]}.isdisjoint({i["response_id"] for i in p2["items"]})
    assert client.get(f"/analyses/{aid}/results?limit=100000", headers=A).status_code == 422   # bounded listing
    only = client.get(f"/analyses/{aid}/results?engine=gemini", headers=A).json()
    assert only["total"] > 0 and all(i["engine"] == "gemini" for i in only["items"])
    assert client.get(f"/analyses/{aid}/results?status=weird", headers=A).status_code == 422


def test_result_detail_has_evidence_components_and_trace(client):
    ds, aid = run_inline(client)
    items = client.get(f"/analyses/{aid}/results", headers=A).json()["items"]
    rec = next(i for i in items if i["kasparro_status"] == "recommended")
    d = client.get(f"/analyses/{aid}/results/{rec['response_id']}", headers=A).json()
    assert d["evidence"] and d["components"] and d["model_calls"][0]["execution_mode"] == "stub"
    assert any(e["label"] == "mention" for e in d["evidence"])
    assert client.get(f"/analyses/{aid}/results/missing", headers=A).status_code == 404


def test_replay_mode_without_recordings_fails_visibly_not_silently(client):
    ds = client.post("/datasets", json=inline(3), headers=A).json()["dataset_id"]
    r = client.post("/analyses", json={"dataset_id": ds, "mode": "replay"}, headers=A)
    wait(client)
    st = client.get(f"/analyses/{r.json()['analysis_id']}", headers=A).json()
    # 2 answers mention Kasparro and need a model (no recording -> failed); 1 has no mention and is decided by rules
    assert st["counts"]["failed"] == 2 and st["counts"]["successful"] == 1 and st["status"] == "completed"
    items = client.get(f"/analyses/{st['analysis_id']}/results?status=failed", headers=A).json()["items"]
    assert len(items) == 2 and all(i["score"] is None and "no recording" in i["failure_reason"] for i in items)
    ok = client.get(f"/analyses/{st['analysis_id']}/results?status=ok", headers=A).json()["items"]
    assert ok[0]["kasparro_status"] == "absent" and "absent_decided_by_rules_no_model_call" in ok[0]["flags"]


def test_retry_endpoint_requeues_only_failures(client, tmp_path):
    ds = client.post("/datasets", json=inline(3), headers=A).json()["dataset_id"]
    aid = client.post("/analyses", json={"dataset_id": ds, "mode": "replay"}, headers=A).json()["analysis_id"]
    wait(client)
    r = client.post(f"/analyses/{aid}/retry", headers=A)
    assert r.status_code == 202 and r.json()["requeued"] == 2
    wait(client)
    assert client.post(f"/analyses/{aid}/retry", headers=R).status_code == 403
    assert client.post(f"/analyses/{aid}/retry", headers=A).json()["requeued"] == 2   # still failing -> re-queued again


def test_restart_resumes_unfinished_analysis(tmp_path):
    """A run is half done (2 real results), one job is orphaned mid-flight, then the process dies.
    A new app instance (the restart) releases the orphan and finishes only the remaining work."""
    s = settings(tmp_path)
    with TestClient(create_app(s)) as c1:
        ds = c1.post("/datasets", json=inline(4), headers=A).json()["dataset_id"]
    conn = connect(s.database_path)
    cfg = AnalysisConfig("stub", "rule-baseline-v1")
    aid, _ = create_analysis(conn, ds, cfg, "analyst")
    run_analysis(s.database_path, aid, StubProvider(), cfg, max_retries=0, timeout_s=5, max_output_tokens=100, max_jobs=2)
    # the 3rd job was claimed by a worker that then died (lease still "valid")
    conn.execute("UPDATE analysis_jobs SET status='running', attempts=1, lease_owner='dead', "
                 "lease_expires_at='2999-01-01T00:00:00.000000Z' WHERE analysis_id=? AND response_id='x2'", (aid,))
    assert conn.execute("SELECT count(*) FROM response_results").fetchone()[0] == 2
    assert conn.execute("SELECT count(*) FROM model_calls").fetchone()[0] == 2
    conn.close()
    with TestClient(create_app(s)) as c2:                       # <- the restart
        assert c2.app.state.executor.wait_idle(60)
        st = c2.get(f"/analyses/{aid}", headers=A).json()
    assert st["status"] == "completed" and st["counts"]["successful"] == 4
    assert st["counts"]["pending"] == 0 and st["counts"]["running"] == 0
    conn = connect(s.database_path)
    assert conn.execute("SELECT count(*) FROM response_results").fetchone()[0] == 4      # no duplicates
    assert conn.execute("SELECT count(*) FROM model_calls").fetchone()[0] == 4           # 2 + 2, not 2 + 4
    conn.close()


@pytest.mark.skipif(not PACK.is_dir(), reason="supplied pack not present")
def test_real_pack_import_and_stub_analysis_end_to_end(client):
    r = client.post("/datasets", headers=A)                      # no body = configured pack
    assert r.status_code == 201 and (r.json()["prompt_count"], r.json()["response_count"], r.json()["citation_count"]) == (50, 150, 2439)
    assert client.post("/datasets", headers=A).status_code == 200
    aid = client.post("/analyses", json={"dataset_id": r.json()["dataset_id"]}, headers=A).json()["analysis_id"]
    assert client.app.state.executor.wait_idle(120)
    st = client.get(f"/analyses/{aid}", headers=A).json()
    assert st["counts"]["eligible"] == 150 and st["counts"]["successful"] + st["counts"]["failed"] + st["counts"]["skipped"] == 150
