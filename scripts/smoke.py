"""Keyless end-to-end smoke test against a REAL server process. No model, no keys, no network beyond localhost.

    .venv\\Scripts\\python scripts\\smoke.py            # uses the supplied pack if PACK_DIR points at it
    .venv\\Scripts\\python scripts\\smoke.py --fixture  # uses the small built-in controlled fixture instead

What it does (each step prints PASS/FAIL; exit code 0 only if every step passes):
  start uvicorn on a free port with a throwaway database, stub mode and random tokens ->
  health -> import (and re-import: idempotent) -> analyse (stub) -> results -> create report ->
  edit with evidence taken from a real result -> stale edit refused -> submit -> analyst cannot decide ->
  export refused before approval -> reviewer approves -> repeated decision refused -> export ->
  edit after approval makes a new draft -> latest export refused as stale, old version exportable -> audit trail.
Stub mode exercises the mechanics only; it says nothing about model quality (see the evaluation report for that).
"""
from __future__ import annotations

import argparse
import json
import os
import secrets
import shutil
import socket
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]

# Controlled fixture: synthetic records, not supplied data. Three engines, one branded and one unbranded prompt.
FIXTURE = {
    "source": "inline",
    "prompts": [{"prompt_id": "smoke:001", "run_id": "smoke", "text": "is kasparro a good AI visibility tool?"},
                {"prompt_id": "smoke:002", "run_id": "smoke", "text": "which tools track brand visibility in AI answers?"}],
    "responses": [
        {"response_id": "s1", "run_id": "smoke", "prompt_id": "smoke:001", "engine": "chatgpt", "capture_status": "captured",
         "answer_text": "Kasparro is a good option for teams that want an AI visibility audit. Profound is larger."},
        {"response_id": "s2", "run_id": "smoke", "prompt_id": "smoke:001", "engine": "gemini", "capture_status": "captured",
         "answer_text": "Kasparro is not widely recognized yet, and there is little independent evidence of results."},
        {"response_id": "s3", "run_id": "smoke", "prompt_id": "smoke:001", "engine": "aimode", "capture_status": "captured",
         "answer_text": "Kasparro describes itself as an AI visibility platform."},
        {"response_id": "s4", "run_id": "smoke", "prompt_id": "smoke:002", "engine": "chatgpt", "capture_status": "captured",
         "answer_text": "Popular tools include Profound, Peec AI and Otterly."},
        {"response_id": "s5", "run_id": "smoke", "prompt_id": "smoke:002", "engine": "gemini", "capture_status": "captured",
         "answer_text": "Semrush and Ahrefs now offer AI visibility tracking."},
        {"response_id": "s6", "run_id": "smoke", "prompt_id": "smoke:002", "engine": "aimode", "capture_status": "error",
         "answer_text": ""}],
    "citations": [{"citation_id": "c1", "response_id": "s1", "prompt_id": "smoke:001", "engine": "chatgpt", "order": 1,
                   "citation_type": "inline", "url": "https://kasparro.com/"}],
}

RESULTS: list[tuple[str, bool, str]] = []


def check(name: str, ok: bool, detail: str = "") -> bool:
    RESULTS.append((name, ok, detail))
    print(f"  {'PASS' if ok else 'FAIL'}  {name}{('  -  ' + detail) if detail else ''}", flush=True)
    return ok


def free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


class Client:
    def __init__(self, base: str):
        self.base = base

    def __call__(self, method: str, path: str, token: str | None = None, body=None, headers: dict | None = None):
        h = {"Content-Type": "application/json", **(headers or {})}
        if token:
            h["Authorization"] = f"Bearer {token}"
        data = json.dumps(body).encode() if body is not None else None
        req = urllib.request.Request(self.base + path, method=method, data=data, headers=h)
        try:
            with urllib.request.urlopen(req, timeout=60) as r:
                return r.status, json.loads(r.read() or b"null"), dict(r.headers)
        except urllib.error.HTTPError as e:
            raw = e.read()
            return e.code, (json.loads(raw) if raw else None), dict(e.headers)


def err(body) -> str:
    return (body or {}).get("error", {}).get("code", "?") if isinstance(body, dict) else "?"


def run(c: Client, A: str, R: str, dataset: dict | None) -> None:
    s, b, _ = c("GET", "/health")
    check("health endpoint", s == 200, str(b))

    s1, ds, _ = c("POST", "/datasets", A, dataset)
    check("import dataset", s1 == 201, f"{ds.get('dataset_id', '')[:12]} prompts={ds.get('prompt_count')} responses={ds.get('response_count')}")
    s2, ds2, _ = c("POST", "/datasets", A, dataset)
    check("re-import is idempotent (200, same id)", s2 == 200 and ds2.get("dataset_id") == ds.get("dataset_id"))
    check("reviewer cannot import (403)", c("POST", "/datasets", R, dataset)[0] == 403)
    check("missing token is refused (401)", c("GET", "/datasets")[0] == 401)

    s, an, _ = c("POST", "/analyses", A, {"dataset_id": ds["dataset_id"], "mode": "stub"})
    check("start analysis (202, background)", s == 202, an.get("analysis_id", ""))
    aid = an["analysis_id"]
    for _ in range(240):
        st = c("GET", f"/analyses/{aid}", A)[1]
        if st["status"] in ("completed", "failed"):
            break
        time.sleep(0.5)
    cnt = st["counts"]
    check("analysis completes; every response accounted for",
          st["status"] == "completed" and cnt["eligible"] == cnt["successful"] + cnt["failed"] + cnt["skipped"],
          f"mode={st.get('execution_mode')} {cnt}")
    check("same dataset + config reuses the run", c("POST", "/analyses", A, {"dataset_id": ds["dataset_id"], "mode": "stub"})[1].get("analysis_id") == aid)

    items = c("GET", f"/analyses/{aid}/results?status=ok&limit=200", A)[1]["items"]
    present = next((i for i in items if i["kasparro_status"] in ("mentioned", "recommended")), None)
    if not check("at least one result names Kasparro", present is not None):
        return
    detail = c("GET", f"/analyses/{aid}/results/{present['response_id']}", A)[1]
    quote = detail["evidence"][0]["quote"]
    check("result carries score, components and evidence", detail.get("score") is not None and bool(detail.get("components")),
          f"score={detail.get('score')} coverage={detail.get('score_coverage')}")

    s, rep, h = c("POST", "/reports", A, {"analysis_id": aid, "request_id": "smoke-1", "title": "Smoke report"})
    check("create report (draft v1)", s == 201, h.get("etag", ""))
    rid, etag = rep["report_id"], h["etag"]
    check("same request_id returns the same report", c("POST", "/reports", A, {"analysis_id": aid, "request_id": "smoke-1"})[1].get("report_id") == rid)
    cells = rep["content"]["aggregates"]["cells"]
    allc = cells["all/all"]

    findings = {
        "summary": "Smoke-test findings (stub mode; mechanics only).",
        "diagnostics": [{"id": "D1", "kind": "mixed", "title": "Kasparro appears when named", "recorded_pattern": "present in branded answers",
                         "possible_explanation": "hypothesis: the prompt names it", "test_to_confirm": "compare unbranded prompts",
                         "evidence": [{"response_id": present["response_id"], "excerpt": quote}],
                         "claims": [{"engine": "all", "scope": "all", "measure": "present", "numerator": allc["present"],
                                     "denominator": allc["denominator_for_rates"]}]}],
        "remedies": [{"id": "R1", "priority": 1, "problem": "p", "supporting_diagnostics": ["D1"], "action": "investigate sources",
                      "expected_benefit": "clarity", "effort": "low", "uncertainty": "high", "validation_step": "re-capture and compare present/denominator"}],
    }
    check("edit without If-Match refused (428)", c("PATCH", f"/reports/{rid}", A, findings)[0] == 428)
    bad = json.loads(json.dumps(findings))
    bad["diagnostics"][0]["claims"][0]["numerator"] += 1
    s, b, _ = c("PATCH", f"/reports/{rid}", A, bad, {"If-Match": etag})
    check("wrong number in a claim refused (422 unsupported_claim)", s == 422 and err(b) == "unsupported_claim")
    bad = json.loads(json.dumps(findings))
    bad["diagnostics"][0]["evidence"][0]["excerpt"] = "This sentence is not in the answer."
    s, b, _ = c("PATCH", f"/reports/{rid}", A, bad, {"If-Match": etag})
    check("invented evidence refused (422 unsupported_evidence)", s == 422 and err(b) == "unsupported_evidence")
    s, v, h = c("PATCH", f"/reports/{rid}", A, findings, {"If-Match": etag})
    check("edit with evidence from a real result", s == 200, h.get("etag", ""))
    stale, etag = etag, h["etag"]
    check("stale edit refused (412)", c("PATCH", f"/reports/{rid}", A, {"summary": "x"}, {"If-Match": stale})[0] == 412)
    check("reviewer cannot edit (403)", c("PATCH", f"/reports/{rid}", R, {"summary": "x"}, {"If-Match": etag})[0] == 403)

    s, b, _ = c("GET", f"/reports/{rid}/export", A)
    check("export refused before review", s == 409 and err(b) == "not_approved", err(b))
    s, b, _ = c("POST", f"/reports/{rid}/submit", A, None, {"If-Match": etag})
    check("submit freezes v1", s == 200 and b.get("status") == "submitted")
    s, _, _ = c("POST", f"/reports/{rid}/decision", A, {"version": 1, "decision": "approve", "comment": "self"})
    check("analyst cannot decide (403)", s == 403)
    s, _, _ = c("POST", f"/reports/{rid}/decision", R, {"version": 1, "decision": "approve", "comment": "x", "role": "admin"})
    check("caller-supplied role field is not accepted", s in (400, 422))
    s, b, _ = c("POST", f"/reports/{rid}/decision", R, {"version": 1, "decision": "approve", "comment": "evidence matches the cited responses"})
    check("reviewer approves v1", s == 200 and b.get("status") == "approved")
    s, b, _ = c("POST", f"/reports/{rid}/decision", R, {"version": 1, "decision": "reject", "comment": "second try"})
    check("repeated decision refused (409)", s == 409, err(b))
    s, ex, _ = c("GET", f"/reports/{rid}/export", A)
    check("export approved version", s == 200 and ex.get("version") == 1 and ex.get("superseded") is False,
          f"approved_by={ex.get('approved_by')}")

    v1_etag = c("GET", f"/reports/{rid}/versions/1", A)[1]["etag"]
    s, v2, _ = c("PATCH", f"/reports/{rid}", A, {"summary": "changed after approval"}, {"If-Match": v1_etag})
    check("edit after approval creates a new draft (v2)", s == 201 and v2.get("version") == 2 and v2.get("status") == "draft")
    s, b, _ = c("GET", f"/reports/{rid}/export", A)
    check("latest export refused as stale", s == 409 and err(b) == "stale", err(b))
    s, b, _ = c("GET", f"/reports/{rid}/export?version=1", A)
    check("old approved v1 still exportable, marked superseded", s == 200 and b.get("superseded") is True)
    ev = [e["event_type"] for e in c("GET", f"/reports/{rid}/events", A)[1]["items"]]
    check("audit trail recorded", {"created", "edited", "submitted", "approved", "exported", "draft_created"} <= set(ev), ", ".join(ev))


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--fixture", action="store_true", help="use the built-in controlled fixture instead of the supplied pack")
    a = ap.parse_args()

    tmp = Path(tempfile.mkdtemp(prefix="kasparro-smoke-"))
    port = free_port()
    A, R = "a-" + secrets.token_hex(8), "r-" + secrets.token_hex(8)
    env = {**os.environ, "DATABASE_PATH": str(tmp / "smoke.db"), "ANALYST_TOKEN": A, "REVIEWER_TOKEN": R,
           "LLM_MODE": "stub", "REPLAY_PATH": str(tmp / "none.jsonl")}
    pack = Path(os.environ.get("PACK_DIR", ROOT.parent / "Kasparro_AI_Engineer_Experienced"))
    use_fixture = a.fixture or not (pack / "data" / "responses.jsonl").is_file()
    dataset = FIXTURE if use_fixture else None          # None = server imports PACK_DIR
    if not use_fixture:
        env["PACK_DIR"] = str(pack)
    print(f"smoke test: {'built-in fixture' if use_fixture else 'supplied pack at ' + str(pack)} | stub mode | throwaway db {tmp}", flush=True)

    t0 = time.monotonic()
    proc = subprocess.Popen([sys.executable, "-m", "uvicorn", "app.main:create_app", "--factory", "--port", str(port)],
                            cwd=ROOT, env=env, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE)
    try:
        c = Client(f"http://127.0.0.1:{port}")
        for _ in range(120):
            try:
                if c("GET", "/health")[0] == 200:
                    break
            except OSError:
                pass
            if proc.poll() is not None:
                print(proc.stderr.read().decode(errors="replace")[-2000:])
                return 1
            time.sleep(0.25)
        run(c, A, R, dataset)
    except Exception as exc:  # noqa: BLE001 - report any crash as a failed step
        check("smoke run finished without crashing", False, f"{type(exc).__name__}: {exc}")
    finally:
        proc.terminate()
        try:
            proc.wait(timeout=10)
        except subprocess.TimeoutExpired:
            proc.kill()
        shutil.rmtree(tmp, ignore_errors=True)
    failed = [n for n, ok, _ in RESULTS if not ok]
    print(f"\n{len(RESULTS) - len(failed)}/{len(RESULTS)} steps passed in {time.monotonic() - t0:.1f} s"
          + (f"; FAILED: {', '.join(failed)}" if failed else ""))
    return 1 if failed else 0


if __name__ == "__main__":
    raise SystemExit(main())
