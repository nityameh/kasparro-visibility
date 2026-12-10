"""Background execution of analysis runs.

Trade-off (decision note): analysis of 150 answers with a local model takes tens of minutes, so POST
/analyses returns 202 immediately and a single background worker thread does the work. Progress is
read from the database (GET /analyses/{id}); because jobs and leases live in SQLite, a restart loses
nothing: startup releases orphaned jobs and re-submits unfinished runs. A queue service (Celery/Redis)
would add moving parts that this scale does not justify; the cost is that a single process owns the work.
"""
from __future__ import annotations

import logging
import threading
from concurrent.futures import ThreadPoolExecutor, wait
from dataclasses import replace
from pathlib import Path

from app.config import Settings

from .pipeline import AnalysisConfig
from .providers import make_provider
from .runner import run_analysis

log = logging.getLogger("analysis")


class AnalysisExecutor:
    def __init__(self, settings: Settings):
        self.settings = settings
        self._pool = ThreadPoolExecutor(max_workers=1, thread_name_prefix="analysis")
        self._inflight: dict[str, object] = {}
        self._lock = threading.Lock()

    def provider_for(self, mode: str, model: str | None):
        s = replace(self.settings, llm_mode=mode, **({"ollama_model": model} if mode == "live_local" and model else {}))
        return make_provider(s, Path(s.replay_path))

    def config_for(self, mode: str) -> tuple[AnalysisConfig, object]:
        provider = self.provider_for(mode, None)
        return AnalysisConfig(execution_mode=mode, model=provider.model,
                              skip_model_when_absent=self.settings.skip_model_when_absent), provider

    def submit(self, analysis_id: str, cfg: AnalysisConfig) -> bool:
        """Queue a run unless it is already queued/running. Returns True if newly submitted."""
        with self._lock:
            if analysis_id in self._inflight:
                return False
            fut = self._pool.submit(self._work, analysis_id, cfg)
            self._inflight[analysis_id] = fut
            return True

    def _work(self, analysis_id: str, cfg: AnalysisConfig) -> None:
        try:
            provider = self.provider_for(cfg.execution_mode, cfg.model)
            s = self.settings
            run_analysis(s.database_path, analysis_id, provider, cfg, max_retries=s.llm_max_retries,
                         timeout_s=s.llm_timeout_s, max_output_tokens=s.llm_max_output_tokens)
        except Exception:  # noqa: BLE001 - leave the run resumable; surfaced in logs and via status
            log.exception("analysis %s aborted; it stays resumable", analysis_id)
        finally:
            with self._lock:
                self._inflight.pop(analysis_id, None)

    def wait_idle(self, timeout: float = 60.0) -> bool:
        with self._lock:
            futs = list(self._inflight.values())
        done, pending = wait(futs, timeout=timeout)
        return not pending

    def shutdown(self) -> None:
        self._pool.shutdown(wait=True, cancel_futures=True)
