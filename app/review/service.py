"""Report versioning, review and export gate. No HTTP in here: it raises ReviewError, the API maps it.

State machine (enforced again by SQL triggers):

    draft --submit--> submitted --approve--> approved   (terminal; export authority lapses at approval_expires_at)
                          |------reject---> rejected    (terminal)
                          |------edit-----> withdrawn   (superseded by a new draft; never approved afterwards)
                          '------deadline-> (expired: derived from expires_at; cannot be decided, never auto-approved)

Policies
* Concurrency: optimistic. Every edit/submit carries the ETag it was based on (If-Match). A stale one is
  refused (412). First writer wins; there is no auto-merge. The client re-reads and re-applies.
* Editing a frozen version (submitted/approved/rejected/withdrawn/expired) never mutates it: it creates the next
  draft version. Editing a SUBMITTED version withdraws it (the reviewer must not approve superseded content).
  Editing an APPROVED version leaves that approval valid for that exact version only.
* A decision names an explicit version and is one conditional UPDATE (status='submitted' AND not expired), so
  repeated or concurrent decisions cannot both win.
* Expiry is derived from stored timestamps and the server clock, so it needs no background job and survives restarts.
* Export of the latest version needs it approved and unexpired; an older approved version is exportable only when
  requested explicitly, and the payload says it is superseded.
"""
from __future__ import annotations

import json
import re
import sqlite3
import uuid
from datetime import datetime, timedelta
from typing import Callable

from pydantic import ValidationError

from app.analysis.rules import locate_quote
from app.db.connection import transaction
from app.report import categories
from app.report.builder import build_content
from app.report.claims import check_claims
from app.report.schema import ReportContent, ReportPatch, canonical, content_hash
from app.timeutil import iso


class ReviewError(Exception):
    """kind: not_found | conflict | precondition_failed | precondition_required | invalid | forbidden"""

    def __init__(self, kind: str, code: str, message: str, details=None):
        super().__init__(message)
        self.kind, self.code, self.message, self.details = kind, code, message, details


# ------------------------------------------------------------------ helpers
def etag(version: int, revision: int) -> str:
    return f'"v{version}-r{revision}"'


_ETAG = re.compile(r'^\s*(?:W/)?"?v(\d+)-r(\d+)"?\s*$')


def parse_etag(value: str | None) -> tuple[int, int] | None:
    if not value:
        return None
    m = _ETAG.match(value)
    return (int(m.group(1)), int(m.group(2))) if m else None


def effective_status(row: dict, now_s: str) -> str:
    st = row["status"]
    if st == "submitted" and row["expires_at"] <= now_s:
        return "expired"
    if st == "approved" and row["approval_expires_at"] <= now_s:
        return "approval_expired"
    return st


def _version_dict(row: sqlite3.Row, now_s: str, with_content: bool = True) -> dict:
    d = dict(row)
    d["effective_status"] = effective_status(d, now_s)
    d["etag"] = etag(d["version"], d["revision"])
    content = d.pop("content_json")
    if with_content:
        d["content"] = json.loads(content)
    return d


def _event(conn, report_id: str, version: int, typ: str, actor: str, ts: str, comment: str | None = None) -> None:
    conn.execute("INSERT INTO review_events (report_id,version,event_type,actor,comment,at) VALUES (?,?,?,?,?,?)",
                 (report_id, version, typ, actor, comment, ts))


def _report(conn, report_id: str) -> sqlite3.Row:
    row = conn.execute("SELECT * FROM reports WHERE report_id=?", (report_id,)).fetchone()
    if not row:
        raise ReviewError("not_found", "not_found", f"report {report_id} not found")
    return row


def _version(conn, report_id: str, version: int) -> sqlite3.Row:
    row = conn.execute("SELECT * FROM report_versions WHERE report_id=? AND version=?", (report_id, version)).fetchone()
    if not row:
        raise ReviewError("not_found", "version_not_found", f"report {report_id} has no version {version}")
    return row


def validate_content(conn, dataset_id: str, content: dict) -> ReportContent:
    """Schema + evidence integrity. Evidence must name a response in this dataset and quote it verbatim."""
    try:
        model = ReportContent.model_validate(content)
    except ValidationError as exc:
        raise ReviewError("invalid", "invalid_report_content", "report content failed validation",
                          [{"field": ".".join(str(x) for x in e["loc"]), "problem": e["msg"]} for e in exc.errors()[:20]])
    problems = []
    for di, d in enumerate(model.diagnostics):
        for ei, ev in enumerate(d.evidence):
            row = conn.execute("SELECT answer_text FROM responses WHERE dataset_id=? AND response_id=?",
                               (dataset_id, ev.response_id)).fetchone()
            path = f"diagnostics[{di}].evidence[{ei}]"
            if not row:
                problems.append({"field": path, "problem": f"response_id {ev.response_id!r} is not in this dataset"})
            elif locate_quote(row["answer_text"], ev.excerpt) is None:
                problems.append({"field": path, "problem": "excerpt does not appear in the cited response"})
    if problems:
        raise ReviewError("invalid", "unsupported_evidence", "evidence does not match the cited responses", problems)
    claim_problems = check_claims(model.model_dump())
    if claim_problems:
        raise ReviewError("invalid", "unsupported_claim", "a stated number does not match the computed results", claim_problems)
    return model


# ------------------------------------------------------------------ create / read
def create_report(conn, analysis_id: str, title: str, actor: str, request_id: str | None, now: datetime) -> tuple[str, bool]:
    ts = iso(now)
    with transaction(conn):
        if request_id:
            ex = conn.execute("SELECT report_id FROM reports WHERE request_id=?", (request_id,)).fetchone()
            if ex:
                return ex["report_id"], False
        run = conn.execute("SELECT dataset_id, status FROM analysis_runs WHERE analysis_id=?", (analysis_id,)).fetchone()
        if not run:
            raise ReviewError("not_found", "not_found", f"analysis {analysis_id} not found")
        if run["status"] != "completed":
            raise ReviewError("conflict", "analysis_not_complete",
                              f"analysis is {run['status']}; a report needs a completed analysis")
        content = build_content(conn, analysis_id, title)
        categories.persist(conn, run["dataset_id"], ts)
        rid = str(uuid.uuid4())
        conn.execute("INSERT INTO reports (report_id,analysis_id,dataset_id,title,request_id,created_by,created_at,"
                     "current_version) VALUES (?,?,?,?,?,?,?,1)",
                     (rid, analysis_id, run["dataset_id"], title, request_id, actor, ts))
        conn.execute("INSERT INTO report_versions (report_id,version,status,revision,content_json,content_hash,"
                     "created_by,created_at,updated_at) VALUES (?,?,?,?,?,?,?,?,?)",
                     (rid, 1, "draft", 0, canonical(content), content_hash(content), actor, ts, ts))
        _event(conn, rid, 1, "created", actor, ts)
    return rid, True


def get_report(conn, report_id: str, now: datetime) -> dict:
    rep = _report(conn, report_id)
    latest = _version(conn, report_id, rep["current_version"])
    return {**dict(rep), "latest": _version_dict(latest, iso(now))}


def list_reports(conn, limit: int, offset: int, now: datetime) -> tuple[list[dict], int]:
    total = conn.execute("SELECT count(*) FROM reports").fetchone()[0]
    rows = conn.execute("SELECT r.*, v.status, v.revision, v.expires_at, v.approval_expires_at FROM reports r JOIN "
                        "report_versions v ON v.report_id=r.report_id AND v.version=r.current_version "
                        "ORDER BY r.created_at DESC, r.report_id LIMIT ? OFFSET ?", (limit, offset)).fetchall()
    now_s = iso(now)
    items = []
    for r in rows:
        d = dict(r)
        d["effective_status"] = effective_status(d, now_s)
        d["etag"] = etag(d["current_version"], d["revision"])
        for k in ("expires_at", "approval_expires_at", "revision"):
            d.pop(k)
        items.append(d)
    return items, total


def list_versions(conn, report_id: str, now: datetime) -> list[dict]:
    _report(conn, report_id)
    now_s = iso(now)
    return [_version_dict(r, now_s, with_content=False) for r in conn.execute(
        "SELECT * FROM report_versions WHERE report_id=? ORDER BY version", (report_id,))]


def get_version(conn, report_id: str, version: int, now: datetime) -> dict:
    _report(conn, report_id)
    return _version_dict(_version(conn, report_id, version), iso(now))


def list_events(conn, report_id: str, limit: int, offset: int) -> tuple[list[dict], int]:
    _report(conn, report_id)
    total = conn.execute("SELECT count(*) FROM review_events WHERE report_id=?", (report_id,)).fetchone()[0]
    rows = conn.execute("SELECT * FROM review_events WHERE report_id=? ORDER BY event_id LIMIT ? OFFSET ?",
                        (report_id, limit, offset)).fetchall()
    return [dict(r) for r in rows], total


# ------------------------------------------------------------------ edit
def _check_precondition(latest: sqlite3.Row, if_match: tuple[int, int] | None) -> None:
    if if_match is None:
        raise ReviewError("precondition_required", "if_match_required",
                          "send the ETag you based this change on in an If-Match header")
    if if_match != (latest["version"], latest["revision"]):
        raise ReviewError("precondition_failed", "stale_edit",
                          "the report changed since you read it; re-read it and re-apply your change",
                          {"current_etag": etag(latest["version"], latest["revision"]),
                           "current_version": latest["version"], "your_etag": etag(*if_match)})


def patch_report(conn, report_id: str, if_match: tuple[int, int] | None, patch: ReportPatch, actor: str,
                 now: datetime) -> tuple[dict, bool]:
    """Apply an edit. Returns (version dict, created_new_version)."""
    ts = iso(now)
    changes = patch.model_dump(exclude_unset=True)
    with transaction(conn):
        rep = _report(conn, report_id)
        latest = _version(conn, report_id, rep["current_version"])
        _check_precondition(latest, if_match)
        old = json.loads(latest["content_json"])
        new = {**old, **changes}
        validate_content(conn, rep["dataset_id"], new)
        new_json = canonical(new)
        if latest["status"] == "draft":
            if new_json == latest["content_json"]:
                return _version_dict(latest, ts), False             # no-op: nothing to record
            n = conn.execute("UPDATE report_versions SET content_json=?, content_hash=?, revision=revision+1, "
                             "updated_at=? WHERE report_id=? AND version=? AND status='draft' AND revision=?",
                             (new_json, content_hash(new), ts, report_id, latest["version"], latest["revision"])).rowcount
            if n != 1:
                raise ReviewError("precondition_failed", "stale_edit", "concurrent edit detected")
            _event(conn, report_id, latest["version"], "edited", actor, ts)
            return _version_dict(_version(conn, report_id, latest["version"]), ts), False
        # frozen version: leave it untouched and start the next draft
        nv = latest["version"] + 1
        if latest["status"] == "submitted":
            conn.execute("UPDATE report_versions SET status='withdrawn', updated_at=? WHERE report_id=? AND version=? "
                         "AND status='submitted'", (ts, report_id, latest["version"]))
            _event(conn, report_id, latest["version"], "withdrawn", actor, ts, f"superseded by draft v{nv}")
        conn.execute("INSERT INTO report_versions (report_id,version,status,revision,content_json,content_hash,created_by,"
                     "created_at,updated_at) VALUES (?,?,?,?,?,?,?,?,?)",
                     (report_id, nv, "draft", 0, new_json, content_hash(new), actor, ts, ts))
        moved = conn.execute("UPDATE reports SET current_version=? WHERE report_id=? AND current_version=?",
                             (nv, report_id, latest["version"])).rowcount
        if moved != 1:
            raise ReviewError("precondition_failed", "stale_edit", "concurrent edit detected")
        _event(conn, report_id, nv, "draft_created", actor, ts, f"from v{latest['version']} ({latest['status']})")
        return _version_dict(_version(conn, report_id, nv), ts), True


# ------------------------------------------------------------------ submit / decide
def submit_report(conn, report_id: str, if_match: tuple[int, int] | None, actor: str, now: datetime,
                  expiry_hours: float) -> dict:
    ts = iso(now)
    with transaction(conn):
        rep = _report(conn, report_id)
        latest = _version(conn, report_id, rep["current_version"])
        _check_precondition(latest, if_match)
        if latest["status"] != "draft":
            raise ReviewError("conflict", "not_a_draft", f"version {latest['version']} is {latest['status']}, not a draft",
                              {"status": latest["status"]})
        content = json.loads(latest["content_json"])
        model = validate_content(conn, rep["dataset_id"], content)       # integrity re-checked at the gate
        if not model.diagnostics or not model.remedies:
            raise ReviewError("invalid", "incomplete_report",
                              "a report needs at least one diagnostic and one remedy before review")
        n = conn.execute("UPDATE report_versions SET status='submitted', submitted_by=?, submitted_at=?, expires_at=?, "
                         "updated_at=? WHERE report_id=? AND version=? AND status='draft' AND revision=?",
                         (actor, ts, iso(now + timedelta(hours=expiry_hours)), ts, report_id, latest["version"],
                          latest["revision"])).rowcount
        if n != 1:
            raise ReviewError("precondition_failed", "stale_edit", "concurrent edit detected")
        _event(conn, report_id, latest["version"], "submitted", actor, ts)
        return _version_dict(_version(conn, report_id, latest["version"]), ts)


def decide(conn, report_id: str, version: int, decision: str, comment: str, actor: str, now: datetime,
           validity_hours: float) -> dict:
    ts = iso(now)
    status = {"approve": "approved", "reject": "rejected"}[decision]
    with transaction(conn):
        _report(conn, report_id)
        row = _version(conn, report_id, version)
        if row["submitted_by"] == actor:
            raise ReviewError("forbidden", "self_review_forbidden", "a submitter may not decide their own submission")
        approval_exp = iso(now + timedelta(hours=validity_hours)) if status == "approved" else None
        # one conditional UPDATE: only a pending, unexpired submission can be decided, and only once
        n = conn.execute("UPDATE report_versions SET status=?, decided_by=?, decided_at=?, decision_comment=?, "
                         "approval_expires_at=?, updated_at=? WHERE report_id=? AND version=? AND status='submitted' "
                         "AND expires_at > ?", (status, actor, ts, comment, approval_exp, ts, report_id, version, ts)).rowcount
        if n != 1:
            cur = _version(conn, report_id, version)
            if cur["status"] == "submitted":
                raise ReviewError("conflict", "review_expired",
                                  "the review deadline passed; it was not approved. The analyst must submit again",
                                  {"expired_at": cur["expires_at"]})
            raise ReviewError("conflict", "not_pending", f"version {version} is {cur['status']}, not awaiting a decision",
                              {"status": cur["status"], "decided_by": cur["decided_by"]})
        _event(conn, report_id, version, status, actor, ts, comment)
        return _version_dict(_version(conn, report_id, version), ts)


# ------------------------------------------------------------------ export gate
def export_report(conn, report_id: str, version: int | None, actor: str, now: datetime) -> dict:
    ts = iso(now)
    with transaction(conn):
        rep = _report(conn, report_id)
        latest_no = rep["current_version"]
        target = version if version is not None else latest_no
        row = _version(conn, report_id, target)
        eff = effective_status(dict(row), ts)
        if eff != "approved":
            if eff == "approval_expired":
                raise ReviewError("conflict", "approval_expired", f"the approval of version {target} lapsed at "
                                  f"{row['approval_expires_at']}; it needs a new review", {"version": target})
            others = [r["version"] for r in conn.execute(
                "SELECT version FROM report_versions WHERE report_id=? AND status='approved' AND approval_expires_at > ? "
                "ORDER BY version", (report_id, ts))]
            code = {"draft": "not_approved", "submitted": "not_approved", "expired": "review_expired",
                    "rejected": "rejected", "withdrawn": "withdrawn"}.get(eff, "not_approved")
            details = {"version": target, "status": eff, "latest_version": latest_no}
            if version is None and others:
                code = "stale"
                details["exportable_versions"] = others
                msg = (f"latest version {latest_no} is {eff}; older approved version(s) {others} exist but must be "
                       "requested explicitly with ?version=N")
            else:
                msg = f"version {target} is {eff}: only an approved, unexpired version can be exported"
            raise ReviewError("conflict", code, msg, details)
        _event(conn, report_id, target, "exported", actor, ts)
        return {
            "report_id": report_id, "version": target, "content_hash": row["content_hash"], "status": "approved",
            "approved_by": row["decided_by"], "approved_at": row["decided_at"], "approval_comment": row["decision_comment"],
            "approval_valid_until": row["approval_expires_at"], "submitted_by": row["submitted_by"],
            "submitted_at": row["submitted_at"], "latest_version": latest_no, "superseded": target != latest_no,
            "exported_at": ts, "content": json.loads(row["content_json"]),
        }
