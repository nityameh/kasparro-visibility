"""Run the REAL local model (Ollama) on a small, fixed sample and record the outputs for replay.

Usage (from repo root):  .venv\\Scripts\\python scripts\\live_sample.py [END [START]]
Writes: replay/recordings.jsonl (model outputs), var/live_sample.json (summary). Prints per-response
latency and what the verifier accepted/rejected, so prompt problems are visible before a full run.
This is a smoke test of the real adapter, not a quality evaluation (sample is tiny and unlabelled).
"""
from __future__ import annotations

import json
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.analysis.extraction import build_request  # noqa: E402
from app.analysis.pipeline import AnalysisConfig, analyse_one  # noqa: E402
from app.analysis.providers import make_provider  # noqa: E402
from app.config import load_settings  # noqa: E402
from app.db.migrate import open_db  # noqa: E402

# Fixed, hand-picked spread: 2 per engine, mix of branded/unbranded, with/without literal mention.
SAMPLE = [
    ("kasparro:ai_shortlisting:001", "chatgpt"), ("kasparro:ai_shortlisting:005", "aimode"),
    ("kasparro:ai_shortlisting:003", "gemini"), ("kasparro:ai_shortlisting:014", "gemini"),
    ("kasparro:ai_shortlisting:036", "chatgpt"), ("kasparro:ai_shortlisting:038", "aimode"),
]


def main() -> None:
    n = int(sys.argv[1]) if len(sys.argv) > 1 else len(SAMPLE)
    start = int(sys.argv[2]) if len(sys.argv) > 2 else 0
    s = load_settings()
    s = type(s)(**{**s.__dict__, "llm_mode": "live_local"})
    provider = make_provider(s, Path(s.replay_path), record=True)
    cfg = AnalysisConfig("live_local", provider.model)
    conn = open_db("var/explore.db")
    out = []
    for pid, eng in SAMPLE[start:n]:
        row = conn.execute("SELECT r.*, p.text q FROM responses r JOIN prompts p ON p.dataset_id=r.dataset_id AND "
                           "p.prompt_id=r.prompt_id WHERE r.prompt_id=? AND r.engine=?", (pid, eng)).fetchone()
        cits = [dict(c) for c in conn.execute("SELECT url, domain FROM citations WHERE response_id=?", (row["response_id"],))]
        t0 = time.monotonic()
        o = analyse_one(dict(row), row["q"], cits, provider, cfg, max_retries=1, timeout_s=s.llm_timeout_s * 2,
                        max_output_tokens=s.llm_max_output_tokens)
        dt = time.monotonic() - t0
        r = o.result
        print(f"{pid[-3:]} {eng:7} {dt:6.1f}s status={r['status']:6} label={r.get('kasparro_status')} neg={r.get('negative')} "
              f"rank={r.get('recommendation_rank')} score={r.get('score')} comp={r.get('competitors')} flags={r.get('flags')} "
              f"fail={r.get('failure_reason')}", flush=True)
        out.append({"prompt_id": pid, "engine": eng, "seconds": round(dt, 1), "result": r,
                    "attempts": [a.__dict__ for a in o.attempts]})
    Path("var").mkdir(exist_ok=True)
    Path(f"var/live_sample_{start}_{n}.json").write_text(json.dumps(out, indent=1, default=str), encoding="utf-8")


if __name__ == "__main__":
    main()
