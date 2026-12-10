"""Report, review and export endpoints.

Who may do what is decided only by the server-side token->role mapping (app/api/auth.py):
  analyst : create, edit (PATCH), submit
  reviewer: decide (approve/reject, with a comment)
  both    : read, export (export is still gated by review state, not by role)
"""
from __future__ import annotations

from typing import Literal, Optional

from fastapi import APIRouter, Depends, Header, Request, Response
from pydantic import BaseModel, ConfigDict, Field

from app.api.auth import ANALYST, REVIEWER, Identity, require
from app.api.errors import ApiError
from app.api.routes_data import db, page_args
from app.report.schema import ReportPatch
from app.review import service as svc
from app.review.service import ReviewError

router = APIRouter(tags=["reports"])

_STATUS = {"not_found": 404, "conflict": 409, "precondition_failed": 412, "precondition_required": 428,
           "invalid": 422, "forbidden": 403}


def _call(fn, *args, **kw):
    try:
        return fn(*args, **kw)
    except ReviewError as e:
        raise ApiError(_STATUS[e.kind], e.code, e.message, e.details)


def _if_match(value: Optional[str]):
    if value is None:
        return None
    parsed = svc.parse_etag(value)
    if parsed is None:
        raise ApiError(400, "bad_if_match", 'If-Match must be an ETag returned by this API, e.g. "v1-r0"')
    return parsed


def _now(request: Request):
    return request.app.state.clock()


def _with_etag(response: Response, v: dict) -> dict:
    response.headers["ETag"] = v["etag"]
    return v


class ReportIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    analysis_id: str = Field(min_length=1)
    title: str = Field(default="Kasparro AI visibility report", min_length=1, max_length=200)
    request_id: Optional[str] = Field(default=None, min_length=1, max_length=100)   # idempotency key


class DecisionIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    version: int = Field(ge=1)                                   # the exact version being decided
    decision: Literal["approve", "reject"]
    comment: str = Field(min_length=1, max_length=2000)


@router.post("/reports", status_code=201, summary="Create a report (draft v1) from a completed analysis; idempotent via request_id")
def create_report(body: ReportIn, request: Request, response: Response, who: Identity = Depends(require(ANALYST))):
    with db(request) as conn:
        rid, created = _call(svc.create_report, conn, body.analysis_id, body.title, who.actor, body.request_id, _now(request))
        out = svc.get_report(conn, rid, _now(request))
    if not created:
        response.status_code = 200
    return _with_etag(response, out["latest"]) | {"report_id": rid, "created": created}


@router.get("/reports", summary="Bounded listing with each report's latest status")
def list_reports(request: Request, pg=Depends(page_args), who: Identity = Depends(require(ANALYST, REVIEWER))):
    limit, offset = pg
    with db(request) as conn:
        items, total = svc.list_reports(conn, limit, offset, _now(request))
    return {"items": items, "total": total, "limit": limit, "offset": offset}


@router.get("/reports/{report_id}", summary="Report with its latest version (findings, evidence, remedies) and ETag")
def get_report(report_id: str, request: Request, response: Response, who: Identity = Depends(require(ANALYST, REVIEWER))):
    with db(request) as conn:
        out = _call(svc.get_report, conn, report_id, _now(request))
    response.headers["ETag"] = out["latest"]["etag"]
    return out


@router.get("/reports/{report_id}/versions", summary="Immutable version history (no content)")
def versions(report_id: str, request: Request, who: Identity = Depends(require(ANALYST, REVIEWER))):
    with db(request) as conn:
        return {"items": _call(svc.list_versions, conn, report_id, _now(request))}


@router.get("/reports/{report_id}/versions/{version}", summary="One exact version with content")
def one_version(report_id: str, version: int, request: Request, response: Response,
                who: Identity = Depends(require(ANALYST, REVIEWER))):
    with db(request) as conn:
        return _with_etag(response, _call(svc.get_version, conn, report_id, version, _now(request)))


@router.get("/reports/{report_id}/events", summary="Append-only audit trail: actor, action, version, comment, time")
def events(report_id: str, request: Request, pg=Depends(page_args), who: Identity = Depends(require(ANALYST, REVIEWER))):
    limit, offset = pg
    with db(request) as conn:
        items, total = _call(svc.list_events, conn, report_id, limit, offset)
    return {"items": items, "total": total, "limit": limit, "offset": offset}


@router.patch("/reports/{report_id}", summary="Edit title/summary/findings. Requires If-Match. Editing a frozen version creates a new draft")
def patch_report(report_id: str, patch: ReportPatch, request: Request, response: Response,
                 if_match: Optional[str] = Header(default=None), who: Identity = Depends(require(ANALYST))):
    with db(request) as conn:
        v, new_version = _call(svc.patch_report, conn, report_id, _if_match(if_match), patch, who.actor, _now(request))
    if new_version:
        response.status_code = 201
    return _with_etag(response, v) | {"new_version_created": new_version}


@router.post("/reports/{report_id}/submit", summary="Freeze the current draft for review. Requires If-Match")
def submit(report_id: str, request: Request, response: Response, if_match: Optional[str] = Header(default=None),
           who: Identity = Depends(require(ANALYST))):
    s = request.app.state.settings
    with db(request) as conn:
        v = _call(svc.submit_report, conn, report_id, _if_match(if_match), who.actor, _now(request), s.review_expiry_hours)
    return _with_etag(response, v)


@router.post("/reports/{report_id}/decision", summary="Reviewer approves or rejects one exact version, with a comment")
def decision(report_id: str, body: DecisionIn, request: Request, response: Response,
             who: Identity = Depends(require(REVIEWER))):
    s = request.app.state.settings
    with db(request) as conn:
        v = _call(svc.decide, conn, report_id, body.version, body.decision, body.comment, who.actor, _now(request),
                  s.approval_validity_hours)
    return _with_etag(response, v)


@router.get("/reports/{report_id}/export", summary="Export an approved, unexpired version. ?version=N required for an older version")
def export(report_id: str, request: Request, version: Optional[int] = None,
           who: Identity = Depends(require(ANALYST, REVIEWER))):
    with db(request) as conn:
        return _call(svc.export_report, conn, report_id, version, who.actor, _now(request))
