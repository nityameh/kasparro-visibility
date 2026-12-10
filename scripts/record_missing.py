"""Complete the replay recordings: call the live local model ONLY for requests that have no recording yet.

    python scripts/record_missing.py

Why: the first full live run (verifier verify_v1) was interrupted, and verify_v2 adds corrective re-asks whose requests
were never recorded. This fills exactly those gaps (plus the 3 synthetic edge cases), so a keyless replay of the whole
analysis becomes possible. Results of this pass are discarded; only the recordings matter. Nothing is invented: every
recording is a real output of the live local model, appended with its own key.
"""
from __future__ import annotations

import sys
import time
from dataclasses import replace
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from app.analysis.pipeline import AnalysisConfig, analyse_one  # noqa: E402
from app.analysis.providers import make_provider  # noqa: E402
from app.analysis.providers.base import LLMProvider, LLMRequest  # noqa: E402
from app.analysis.providers.replay import ReplayProvider  # noqa: E402
from app.analysis.rules import find_mentions  # noqa: E402
from app.config import load_settings  # noqa: E402
from app.evaluation.gold import load_gold, load_pack_sources, resolve  # noqa: E402


class ReplayThenLive(LLMProvider):
    mode = "live_local"

    def __init__(self, replay: ReplayProvider, live: LLMProvider):
        self.replay, self.live, self.model, self.live_calls = replay, live, live.model, 0

    def complete(self, req: LLMRequest):
        if req.key in self.replay._recs:
            return self.replay.complete(req)
        self.live_calls += 1
        print(f"   live call #{self.live_calls} ({req.task}, key {req.key[:10]})", flush=True)
        return self.live.complete(req)


def main() -> None:
    s = replace(load_settings(), llm_mode="live_local")
    path = Path(s.replay_path)
    live = make_provider(s, path, record=True)              # records every live output it produces
    prov = ReplayThenLive(ReplayProvider(path), live)
    cfg = AnalysisConfig("live_local", live.model, skip_model_when_absent=True)
    packs = load_pack_sources(s.pack_dir)
    _, cases = load_gold()
    todo = [x for x in packs.values() if find_mentions(x.answer_text)]
    todo += [resolve(c, packs) for c in cases if c["source"] == "synthetic"]
    print(f"{len(todo)} model-bound answers; model={live.model}", flush=True)
    t0 = time.monotonic()
    for i, src in enumerate(todo, 1):
        before = prov.live_calls
        o = analyse_one({"response_id": src.response_id, "answer_text": src.answer_text, "capture_status": src.capture_status},
                        src.question, src.citations, prov, cfg, max_retries=s.llm_max_retries, timeout_s=s.llm_timeout_s,
                        max_output_tokens=s.llm_max_output_tokens)
        # the replay provider is rebuilt lazily so later keys see recordings made in this run
        prov.replay = ReplayProvider(path)
        if prov.live_calls != before:
            print(f"[{(time.monotonic() - t0) / 60:5.1f} min] {i}/{len(todo)} {src.prompt_id[-7:]} {src.engine} -> "
                  f"{o.result['status']} {o.result.get('kasparro_status') or o.result.get('failure_reason')}", flush=True)
    print(f"done; {prov.live_calls} live calls in {(time.monotonic() - t0) / 60:.1f} min", flush=True)


if __name__ == "__main__":
    main()
