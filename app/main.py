"""Application factory. Reports/review routes are added in Phase 2 under app/api/."""
from __future__ import annotations

import json
import logging
from contextlib import asynccontextmanager

from fastapi import FastAPI

from app.analysis.executor import AnalysisExecutor
from app.analysis.pipeline import AnalysisConfig
from app.analysis.runner import recover_on_startup
from app.api import errors
from app.api.auth import validate_token_config
from app.api.routes_data import router as data_router
from app.api.routes_reports import router as reports_router
from app.config import Settings, load_settings
from app.db.migrate import open_db
from app.timeutil import utcnow

log = logging.getLogger("app")
VERSION = "0.1.0"


def create_app(settings: Settings | None = None, clock=utcnow) -> FastAPI:
    settings = settings or load_settings()
    validate_token_config(settings)          # refuse to start with identical tokens
    if not settings.analyst_token or not settings.reviewer_token:
        log.warning("ANALYST_TOKEN/REVIEWER_TOKEN not both set: the unset role cannot authenticate (fail closed)")

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        conn = open_db(settings.database_path)          # applies migrations
        try:
            released = recover_on_startup(conn)          # jobs orphaned by a previous crash
            resumable = conn.execute(
                "SELECT analysis_id, config_json FROM analysis_runs WHERE status IN ('queued','running')").fetchall()
        finally:
            conn.close()
        for r in resumable:
            app.state.executor.submit(r["analysis_id"], AnalysisConfig.from_dict(json.loads(r["config_json"])))
        log.info("startup: released %d orphaned job(s), resumed %d run(s)", released, len(resumable))
        yield
        app.state.executor.shutdown()

    app = FastAPI(
        title="Kasparro AI Visibility Analysis", version=VERSION, lifespan=lifespan,
        description=("Analyses saved AI answers for brand visibility, with a human review gate on export. "
                     "Authenticate with `Authorization: Bearer <token>`; roles come from server configuration."),
    )
    app.state.settings = settings
    app.state.clock = clock                  # injectable so expiry is testable without sleeping
    app.state.executor = AnalysisExecutor(settings)
    errors.install(app)
    app.include_router(data_router)
    app.include_router(reports_router)

    @app.get("/health", tags=["meta"], summary="Liveness and basic readiness")
    def health() -> dict:
        db_ok = True
        try:
            c = open_db(settings.database_path)
            c.execute("SELECT 1").fetchone()
            c.close()
        except Exception:  # noqa: BLE001
            db_ok = False
        return {"status": "ok" if db_ok else "degraded", "service": "kasparro-visibility", "version": VERSION,
                "database": "ok" if db_ok else "unavailable", "llm_mode": settings.llm_mode}

    return app
