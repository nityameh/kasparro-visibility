"""Live-model extras for the evaluation (slow on CPU; run when the machine is otherwise idle).

    python scripts/live_eval_extras.py repeat   # 5 gold cases through the live model twice -> eval/results/variability.json
    python scripts/live_eval_extras.py fix      # re-run the 3 responses that FAILED under verify_v1, live, with verify_v2

Both call the real local model through Ollama and record outputs to REPLAY_PATH. They are not part of the unit tests.
"""
from __future__ import annotations

import json
import sys
import time
from dataclasses import replace
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from app.analysis.pipeline import AnalysisConfig, analyse_one  # noqa: E402
from app.analysis.providers import make_provider  # noqa: E402
from app.config import load_settings  # noqa: E402
from app.evaluation import metrics as M  # noqa: E402
from app.evaluation.gold import load_gold, load_pack_sources, resolve  # noqa: E402

REPEAT_CASES = ["t03", "t01", "f10", "f06", "f17"]       # all three engines; recommended, negative, look-alike
# responses that failed in the full live run under verify_v1 (prompt number, engine): 2 presence contradictions, 1 over-long quote
FIX_TARGETS = [("013", "aimode"), ("006", "aimode"), ("004", "aimode")]


def _setup():
    s = replace(load_settings(), llm_mode="live_local")
    provider = make_provider(s, Path(s.replay_path), record=True)
    cfg = AnalysisConfig("live_local", provider.model, skip_model_when_absent=s.skip_model_when_absent)
    _, cases = load_gold()
    packs = load_pack_sources(s.pack_dir)
    return s, provider, cfg, {c["case_id"]: c for c in cases}, packs


def _one(s, provider, cfg, case, packs):
    src = resolve(case, packs)
    t0 = time.monotonic()
    o = analyse_one({"response_id": src.response_id, "answer_text": src.answer_text, "capture_status": src.capture_status},
                    src.question, src.citations, provider, cfg, max_retries=s.llm_max_retries, timeout_s=s.llm_timeout_s,
                    max_output_tokens=s.llm_max_output_tokens)
    r = o.result
    return {"status": r["status"], "failure_reason": r.get("failure_reason"), "kasparro_status": r.get("kasparro_status"),
            "negative": r.get("negative"), "competitors": r.get("competitors"), "flags": r.get("flags"),
            "calls": len(o.attempts), "wall_s": round(time.monotonic() - t0, 1)}


def repeat() -> None:
    s, provider, cfg, cases, packs = _setup()
    runs = []
    for cid in REPEAT_CASES:
        a, b = (_one(s, provider, cfg, cases[cid], packs) for _ in range(2))
        row = {"case_id": cid, "run1": a, "run2": b}
        if a["status"] == b["status"] == "ok":
            row["same_status"] = a["kasparro_status"] == b["kasparro_status"]
            row["same_negative"] = a["negative"] == b["negative"]
            row["competitor_jaccard"] = round(M.jaccard(a["competitors"], b["competitors"]), 2)
        runs.append(row)
        print(cid, {k: row.get(k) for k in ("same_status", "same_negative", "competitor_jaccard")}, a["wall_s"], b["wall_s"], flush=True)
    both = [r for r in runs if "same_status" in r]
    summary = (f"Config: `{provider.model}` via Ollama, temperature 0, num_ctx 8192, max {s.llm_max_output_tokens} output tokens, "
               f"CPU only, cost 0 (local). {len(runs)} cases x 2 runs. Same status {sum(r['same_status'] for r in both)}/{len(both)}; "
               f"same negative {sum(r['same_negative'] for r in both)}/{len(both)}; mean competitor Jaccard "
               f"{round(sum(r['competitor_jaccard'] for r in both) / len(both), 2) if both else 'n/a'}; "
               f"wall time per call {', '.join(str(r['run1']['wall_s']) + '/' + str(r['run2']['wall_s']) + ' s' for r in runs)}.")
    out = {"model": provider.model, "cases": runs, "summary": summary}
    p = ROOT / "eval" / "results" / "variability.json"
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps(out, indent=1), encoding="utf-8")
    print(summary)


def fix() -> None:
    s, provider, cfg, cases, packs = _setup()
    out = []
    for num, eng in FIX_TARGETS:
        src = next(x for x in packs.values() if x.prompt_id.endswith(":" + num) and x.engine == eng)
        case = {"case_id": f"{num}:{eng}", "source": "supplied", "response_id": src.response_id}
        r = _one(s, provider, cfg, case, packs)
        out.append({"target": f"{num}:{eng}", "response_id": src.response_id, "result": r})
        print(num, eng, r["status"], r.get("kasparro_status"), r["failure_reason"], r["flags"], r["wall_s"], "s", flush=True)
    p = ROOT / "eval" / "results" / "fix_check.json"
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps({"verifier": cfg.verifier_version, "model": provider.model, "results": out}, indent=1), encoding="utf-8")


if __name__ == "__main__":
    {"repeat": repeat, "fix": fix}[sys.argv[1]]()
