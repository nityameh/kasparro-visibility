"""Run the full analysis with the REAL local model, resumably, recording every model output for replay.

    .venv\\Scripts\\python scripts\\run_live_analysis.py

What it does
  * imports the pack (idempotent), creates (or reuses) the live_local analysis run for the current config
  * answers whose prose never names Kasparro are decided by text rules (no model call, flagged); only the
    answers that DO mention it go to the model (about 72 of 150, roughly 2-3 hours of CPU)
  * every real model output is appended to REPLAY_PATH, so the run can later be reproduced keyless
  * safe to stop (Ctrl-C) and restart: finished results are kept; an interrupted job is released and redone
Do not run the API server against the same database at the same time (single-process assumption).
"""
from __future__ import annotations

import sys
import time
from dataclasses import replace
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.analysis.pipeline import AnalysisConfig  # noqa: E402
from app.analysis.providers import make_provider  # noqa: E402
from app.analysis.runner import analysis_status, create_analysis, recover_on_startup, run_analysis  # noqa: E402
from app.config import load_settings  # noqa: E402
from app.db.migrate import open_db  # noqa: E402
from app.ingest.importer import import_dataset, parse_records, read_pack_dir  # noqa: E402


def main() -> None:
    mode = sys.argv[1] if len(sys.argv) > 1 else "live_local"      # `replay` re-runs from recorded live outputs, keyless
    if mode not in ("live_local", "replay"):
        raise SystemExit("usage: run_live_analysis.py [live_local|replay]")
    s = replace(load_settings(), llm_mode=mode)
    provider = make_provider(s, Path(s.replay_path), record=(mode == "live_local"))
    cfg = AnalysisConfig(mode, provider.model, skip_model_when_absent=s.skip_model_when_absent)
    conn = open_db(s.database_path)
    print(f"model={provider.model} timeout={s.llm_timeout_s}s retries={s.llm_max_retries} "
          f"skip_model_when_absent={cfg.skip_model_when_absent} db={s.database_path} recordings={s.replay_path}", flush=True)
    print("released orphaned jobs:", recover_on_startup(conn), flush=True)
    ds = import_dataset(conn, parse_records(read_pack_dir(s.pack_dir)), "analyst")
    aid, created = create_analysis(conn, ds.dataset_id, cfg, "analyst")
    print(f"dataset {ds.dataset_id[:12]} ({'new' if ds.created else 'existing'}) | analysis {aid} ({'new' if created else 'resuming'})", flush=True)
    t0, last = time.monotonic(), time.monotonic()
    while True:
        out = run_analysis(s.database_path, aid, provider, cfg, max_retries=s.llm_max_retries,
                           timeout_s=s.llm_timeout_s, max_output_tokens=s.llm_max_output_tokens,
                           worker="live-script", max_jobs=1)
        if out["processed"] == 0 and out["lost_lease"] == 0:
            break
        now = time.monotonic()
        c = analysis_status(conn, aid)["counts"]
        if now - last > 20 or c["pending"] == 0:          # absent-by-rules jobs are instant; print on slower beats
            print(f"[{(now - t0) / 60:6.1f} min] done={c['successful']} failed={c['failed']} skipped={c['skipped']} "
                  f"remaining={c['pending'] + c['running']}", flush=True)
            last = now
    st = analysis_status(conn, aid)
    print("FINISHED:", st["status"], st["counts"], f"coverage={st['coverage']}", flush=True)


if __name__ == "__main__":
    main()
