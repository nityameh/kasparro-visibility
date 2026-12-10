"""Datasets and analyses endpoints."""
from __future__ import annotations

import json
from contextlib import contextmanager
from typing import Any, Literal, Optional

from fastapi import APIRouter, Depends, Query, Request, Response
from pydantic import BaseModel, ConfigDict, Field

from app.analysis.runner import analysis_status, create_analysis, retry_failed
from app.api.auth import ANALYST, REVIEWER, Identity, require
from app.api.errors import ApiError
from app.db.connection import connect
from app.ingest.importer import ImportRejected, import_dataset, parse_records, read_pack_dir

router = APIRouter()
MAX_PAGE = 200


@contextmanager
def db(request: Request):
    """One short-lived connection per request, opened and closed in the same thread."""
    conn = connect(request.app.state.settings.database_path)
    try:
        yield conn
    finally:
        conn.close()


def page_args(limit: int = Query(50, ge=1, le=MAX_PAGE), offset: int = Query(0, ge=0)) -> tuple[int, int]:
    return limit, offset


# ---------------------------------------------------------------- datasets
class DatasetIn(BaseModel):
    """Either import the configured pack (default) or supply records inline."""
    model_config = ConfigDict(extra="forbid")
    source: Literal["pack", "inline"] = "pack"
    prompts: Optional[list[Any]] = Field(default=None, max_length=20_000)
    responses: Optional[list[Any]] = Field(default=None, max_length=20_000)
    citations: Optional[list[Any]] = Field(default=None, max_length=20_000)


@router.post("/datasets", status_code=201, tags=["datasets"], summary="Import and validate a dataset (idempotent)")
def post_dataset(request: Request, response: Response, body: DatasetIn | None = None,
                 who: Identity = Depends(require(ANALYST))):
    body = body or DatasetIn()
    try:
        if body.source == "pack":
            raw = read_pack_dir(request.app.state.settings.pack_dir)
        else:
            raw = {"prompts": body.prompts or [], "responses": body.responses or [], "citations": body.citations or []}
        with db(request) as conn:
            res = import_dataset(conn, parse_records(raw), who.actor)
    except ImportRejected as exc:
        raise ApiError(422, "import_rejected", str(exc), exc.errors[:20])
    if not res.created:
        response.status_code = 200      # same content already imported: nothing written
    out = res.as_dict()
    out["errors"] = out["errors"][:50]
    out["errors_truncated"] = res.error_count > len(out["errors"])
    return out


@router.get("/datasets", tags=["datasets"])
def list_datasets(request: Request, pg=Depends(page_args), who: Identity = Depends(require(ANALYST, REVIEWER))):
    limit, offset = pg
    with db(request) as conn:
        total = conn.execute("SELECT count(*) FROM datasets").fetchone()[0]
        rows = conn.execute("SELECT * FROM datasets ORDER BY imported_at DESC, dataset_id LIMIT ? OFFSET ?",
                            (limit, offset)).fetchall()
    return {"items": [dict(r) for r in rows], "total": total, "limit": limit, "offset": offset}


@router.get("/datasets/{dataset_id}", tags=["datasets"])
def get_dataset(dataset_id: str, request: Request, who: Identity = Depends(require(ANALYST, REVIEWER))):
    with db(request) as conn:
        row = conn.execute("SELECT * FROM datasets WHERE dataset_id=?", (dataset_id,)).fetchone()
        if not row:
            raise ApiError(404, "not_found", f"dataset {dataset_id} not found")
        errs = conn.execute("SELECT file_name, line_no, reason FROM import_errors WHERE dataset_id=? "
                            "ORDER BY error_id LIMIT 50", (dataset_id,)).fetchall()
    return {**dict(row), "import_errors": [dict(e) for e in errs]}


# ---------------------------------------------------------------- analyses
class AnalysisIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    dataset_id: str = Field(min_length=1)
    mode: Optional[Literal["stub", "replay", "live_local"]] = None   # default: server LLM_MODE


def _submit(request: Request, analysis_id: str, cfg) -> None:
    request.app.state.executor.submit(analysis_id, cfg)


@router.post("/analyses", status_code=202, tags=["analyses"],
             summary="Start (or reuse) an analysis run; processing is asynchronous")
def post_analysis(body: AnalysisIn, request: Request, response: Response, who: Identity = Depends(require(ANALYST))):
    ex = request.app.state.executor
    mode = body.mode or request.app.state.settings.llm_mode
    try:
        cfg, _ = ex.config_for(mode)
    except ValueError as exc:
        raise ApiError(422, "unsupported_mode", str(exc))
    with db(request) as conn:
        try:
            aid, created = create_analysis(conn, body.dataset_id, cfg, who.actor)
        except LookupError as exc:
            raise ApiError(404, "not_found", str(exc))
        status = analysis_status(conn, aid)
    if status["in_progress"]:
        _submit(request, aid, cfg)       # new run, or an interrupted run being resumed
    else:
        response.status_code = 200       # reuse of a finished run: nothing to do
    status["created"] = created
    status["reused"] = not created
    return status


@router.get("/analyses", tags=["analyses"])
def list_analyses(request: Request, pg=Depends(page_args), who: Identity = Depends(require(ANALYST, REVIEWER))):
    limit, offset = pg
    with db(request) as conn:
        total = conn.execute("SELECT count(*) FROM analysis_runs").fetchone()[0]
        ids = [r[0] for r in conn.execute("SELECT analysis_id FROM analysis_runs ORDER BY created_at DESC, "
                                          "analysis_id LIMIT ? OFFSET ?", (limit, offset))]
        items = [analysis_status(conn, i) for i in ids]
    return {"items": items, "total": total, "limit": limit, "offset": offset}


@router.get("/analyses/{analysis_id}", tags=["analyses"], summary="Run status with eligible/successful/failed/skipped counts")
def get_analysis(analysis_id: str, request: Request, who: Identity = Depends(require(ANALYST, REVIEWER))):
    with db(request) as conn:
        st = analysis_status(conn, analysis_id)
    if not st:
        raise ApiError(404, "not_found", f"analysis {analysis_id} not found")
    return st


@router.post("/analyses/{analysis_id}/retry", status_code=202, tags=["analyses"],
             summary="Re-queue failed responses only; completed results are never recomputed")
def retry_analysis(analysis_id: str, request: Request, who: Identity = Depends(require(ANALYST))):
    with db(request) as conn:
        try:
            n = retry_failed(conn, analysis_id)
        except LookupError as exc:
            raise ApiError(404, "not_found", str(exc))
        st = analysis_status(conn, analysis_id)
        cfg_d = st["config"]
    from app.analysis.pipeline import AnalysisConfig
    cfg = AnalysisConfig(cfg_d["execution_mode"], cfg_d["model"], cfg_d["prompt_version"],
                         cfg_d["scoring_version"], cfg_d["verifier_version"])
    if n:
        _submit(request, analysis_id, cfg)
    st["requeued"] = n
    return st


def _row(r) -> dict:
    d = dict(r)
    for k in ("competitors_json", "components_json", "flags_json", "evidence_json"):
        if k in d:
            d[k[:-5]] = json.loads(d.pop(k)) if d[k] else None
    return d


@router.get("/analyses/{analysis_id}/results", tags=["analyses"], summary="Paginated per-response results")
def list_results(analysis_id: str, request: Request, pg=Depends(page_args),
                 status: Optional[Literal["ok", "failed", "skipped"]] = None,
                 engine: Optional[Literal["aimode", "chatgpt", "gemini"]] = None,
                 who: Identity = Depends(require(ANALYST, REVIEWER))):
    limit, offset = pg
    with db(request) as conn:
        run = conn.execute("SELECT dataset_id, config_hash FROM analysis_runs WHERE analysis_id=?", (analysis_id,)).fetchone()
        if not run:
            raise ApiError(404, "not_found", f"analysis {analysis_id} not found")
        where, args = "r.dataset_id=? AND r.config_hash=?", [run["dataset_id"], run["config_hash"]]
        if status:
            where += " AND r.status=?"; args.append(status)
        if engine:
            where += " AND s.engine=?"; args.append(engine)
        base = ("FROM response_results r JOIN responses s ON s.dataset_id=r.dataset_id AND s.response_id=r.response_id "
                f"WHERE {where}")
        total = conn.execute(f"SELECT count(*) {base}", args).fetchone()[0]
        rows = conn.execute(f"SELECT r.*, s.engine, s.prompt_id {base} ORDER BY r.response_id LIMIT ? OFFSET ?",
                            [*args, limit, offset]).fetchall()
    return {"items": [_row(r) for r in rows], "total": total, "limit": limit, "offset": offset}


@router.get("/analyses/{analysis_id}/results/{response_id}", tags=["analyses"],
            summary="One result with evidence, score components and the model-call trace")
def get_result(analysis_id: str, response_id: str, request: Request,
               who: Identity = Depends(require(ANALYST, REVIEWER))):
    with db(request) as conn:
        run = conn.execute("SELECT dataset_id, config_hash FROM analysis_runs WHERE analysis_id=?", (analysis_id,)).fetchone()
        row = run and conn.execute(
            "SELECT r.*, s.engine, s.prompt_id FROM response_results r JOIN responses s ON s.dataset_id=r.dataset_id "
            "AND s.response_id=r.response_id WHERE r.dataset_id=? AND r.response_id=? AND r.config_hash=?",
            (run["dataset_id"], response_id, run["config_hash"])).fetchone()
        if not row:
            raise ApiError(404, "not_found", "result not found for this analysis")
        calls = conn.execute("SELECT attempt, execution_mode, model, outcome, error_detail, output_chars, latency_ms, "
                             "started_at FROM model_calls WHERE analysis_id=? AND response_id=? ORDER BY call_id",
                             (analysis_id, response_id)).fetchall()
    return {**_row(row), "model_calls": [dict(c) for c in calls]}
