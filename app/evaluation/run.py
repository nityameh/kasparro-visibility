"""One command: rerun the whole evaluation and write a readable comparison report.

    python -m app.evaluation.run                         # baseline + model replayed from the live recording
    python -m app.evaluation.run --model-mode live_local # call the local model (slow on CPU) and record outputs
    python -m app.evaluation.run --model-mode none       # baseline only (no recording, no model)

Output: eval/results/<label>/report.md and results.json
"""
from __future__ import annotations

import argparse
import json
import sqlite3
from dataclasses import replace
from datetime import datetime, timezone
from pathlib import Path

from app.analysis.pipeline import AnalysisConfig
from app.analysis.providers import make_provider
from app.analysis.providers.stub import StubProvider
from app.config import load_settings

from . import harness
from .gold import GOLD_PATH, check_integrity, load_gold, load_pack_sources
from .report import render

ROOT = Path(__file__).resolve().parents[2]


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--model-mode", choices=["replay", "live_local", "none"], default="replay")
    ap.add_argument("--label", default="latest")
    ap.add_argument("--out", default=str(ROOT / "eval" / "results"), help="output root directory")
    ap.add_argument("--gold", default=str(GOLD_PATH))
    ap.add_argument("--db", default=None, help="database whose stored scores should be re-derived (optional)")
    args = ap.parse_args(argv)

    s = load_settings()
    meta, cases = load_gold(Path(args.gold))
    try:
        packs = load_pack_sources(s.pack_dir)
    except FileNotFoundError:
        packs = None
    cases_ok = [c for c in cases if c["source"] == "synthetic" or packs is not None]
    integrity = check_integrity(cases, packs)
    if packs is None:
        integrity.append(f"supplied pack not found at {s.pack_dir!r}: {len(cases) - len(cases_ok)} supplied cases NOT evaluated")
    kw = dict(max_retries=s.llm_max_retries, timeout_s=s.llm_timeout_s, max_output_tokens=s.llm_max_output_tokens)

    systems: dict[str, dict] = {}
    rows_by_system: dict[str, list[dict]] = {}
    base_cfg = AnalysisConfig("stub", "stub-keyword-baseline")
    rows_by_system["baseline (keyword stub)"] = harness.run_system(StubProvider(), base_cfg, cases_ok, packs, **kw, sleep=lambda x: None)
    systems["baseline (keyword stub)"] = {"execution_mode": "stub", "model": "keyword baseline (no model)",
                                           "quality_note": "A deliberately simple baseline, not a model."}
    if args.model_mode != "none":
        st = replace(s, llm_mode=args.model_mode)
        provider = make_provider(st, Path(s.replay_path), record=(args.model_mode == "live_local"))
        cfg = AnalysisConfig(args.model_mode, provider.model, skip_model_when_absent=s.skip_model_when_absent)
        name = f"model ({args.model_mode})"
        rows_by_system[name] = harness.run_system(provider, cfg, cases_ok, packs, **kw)
        note = ("Replays outputs recorded from the live local model: it reproduces those outputs and measures them, "
                "but is NOT an independent quality trial; a case without a recording fails visibly."
                if args.model_mode == "replay" else "Live local-model calls; outputs are recorded for later replay.")
        systems[name] = {"execution_mode": args.model_mode, "model": provider.model, "quality_note": note}

    results = {}
    for name, rows in rows_by_system.items():
        res = {}
        for split in ("tune", "final", "edge"):
            sub = [r for r in rows if r["split"] == split]
            if sub:
                res[split] = harness.grade(sub, cases_ok)
        res["all"] = harness.grade(rows, cases_ok)
        results[name] = res

    score_check = harness.check_score_arithmetic(ROOT / "eval" / "score_cases_v1.json")
    stored = None
    if args.db and Path(args.db).is_file():
        conn = sqlite3.connect(args.db)
        conn.row_factory = sqlite3.Row
        run = conn.execute("SELECT dataset_id, config_hash FROM analysis_runs WHERE execution_mode!='stub' "
                           "ORDER BY created_at DESC LIMIT 1").fetchone() or conn.execute(
            "SELECT dataset_id, config_hash FROM analysis_runs ORDER BY created_at DESC LIMIT 1").fetchone()
        if run:
            stored = harness.check_stored_scores(conn, run["dataset_id"], run["config_hash"])
    var_path = Path(args.out) / "variability.json"
    variability = json.loads(var_path.read_text(encoding="utf-8")) if var_path.is_file() else None
    run_info = {"generated_at": datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M UTC"), "systems": systems,
                "model_mode": args.model_mode}
    out_dir = Path(args.out) / args.label
    out_dir.mkdir(parents=True, exist_ok=True)
    (out_dir / "report.md").write_text(render(meta, run_info, results, score_check, stored, integrity, variability), encoding="utf-8")
    (out_dir / "results.json").write_text(json.dumps({"run_info": run_info, "results": results, "rows": rows_by_system,
                                                      "score_check": score_check, "stored_score_check": stored,
                                                      "integrity_problems": integrity}, indent=1, ensure_ascii=False), encoding="utf-8")
    print(f"wrote {out_dir / 'report.md'}")
    ok = score_check["ok"] and not integrity
    print("score arithmetic:", "PASS" if score_check["ok"] else "FAIL", "| gold integrity:", "PASS" if not integrity else f"{len(integrity)} problem(s)")
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
