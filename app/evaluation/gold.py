"""Gold labels: loading and integrity checks.

The gold file stores labels and short verbatim evidence excerpts. For supplied cases the answer text itself is
NOT copied into the gold file; it is read from the pack, and every excerpt is re-verified against it so a
label can never silently drift away from its source.
"""
from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path

from app.analysis.rules import locate_quote

GOLD_PATH = Path(__file__).resolve().parents[2] / "eval" / "gold_v1.jsonl"
SPLITS = ("tune", "final", "edge")


@dataclass
class Source:
    response_id: str
    prompt_id: str
    engine: str
    question: str
    answer_text: str
    capture_status: str
    citations: list[dict]


def load_gold(path: Path = GOLD_PATH) -> tuple[dict, list[dict]]:
    lines = [json.loads(x) for x in Path(path).read_text(encoding="utf-8").splitlines() if x.strip()]
    meta, cases = lines[0]["_meta"], lines[1:]
    ids = [c["case_id"] for c in cases]
    if len(set(ids)) != len(ids):
        raise ValueError("duplicate case_id in gold file")
    for c in cases:
        if c["split"] not in SPLITS:
            raise ValueError(f"{c['case_id']}: unknown split {c['split']!r}")
    return meta, cases


def load_pack_sources(pack_dir: str | Path) -> dict[str, Source]:
    base = Path(pack_dir) / "data"
    prompts = {}
    for line in (base / "prompts.jsonl").read_text(encoding="utf-8").splitlines():
        if line.strip():
            p = json.loads(line)
            prompts[p["prompt_id"]] = p["text"]
    cits: dict[str, list[dict]] = {}
    for line in (base / "citations.jsonl").read_text(encoding="utf-8").splitlines():
        if line.strip():
            c = json.loads(line)
            cits.setdefault(c["response_id"], []).append({"url": c.get("url", ""), "domain": c.get("domain")})
    out = {}
    for line in (base / "responses.jsonl").read_text(encoding="utf-8").splitlines():
        if line.strip():
            r = json.loads(line)
            out[r["response_id"]] = Source(r["response_id"], r["prompt_id"], r["engine"], prompts.get(r["prompt_id"], ""),
                                           r.get("answer_text") or "", r.get("capture_status", ""), cits.get(r["response_id"], []))
    return out


def resolve(case: dict, packs: dict[str, Source] | None) -> Source:
    if case["source"] == "synthetic":
        return Source(case["response_id"], case["prompt_id"], case["engine"], case["question"], case["answer_text"],
                      "captured", case.get("citations", []))
    if packs is None or case["response_id"] not in packs:
        raise KeyError(f"{case['case_id']}: response {case['response_id']} is not in the supplied pack")
    return packs[case["response_id"]]


def check_integrity(cases: list[dict], packs: dict[str, Source] | None) -> list[str]:
    """Return a list of problems (empty = gold is consistent with its sources)."""
    problems = []
    for c in cases:
        try:
            src = resolve(c, packs)
        except KeyError as exc:
            problems.append(str(exc))
            continue
        if src.engine != c["engine"] or src.prompt_id != c["prompt_id"]:
            problems.append(f"{c['case_id']}: engine/prompt do not match the source response")
        for ev in c["evidence"]:
            if locate_quote(src.answer_text, ev["excerpt"]) is None:
                problems.append(f"{c['case_id']}: evidence excerpt not found in source ({ev['label']})")
        lab = c["labels"]
        if lab["kasparro_status"] == "absent" and lab["negative"]:
            problems.append(f"{c['case_id']}: negative requires Kasparro to be present")
        if lab["kasparro_status"] != "absent" and not any(e["label"] == "mention" for e in c["evidence"]):
            problems.append(f"{c['case_id']}: a present label needs a 'mention' evidence excerpt")
        if lab["negative"] and not any(e["label"] == "negative" for e in c["evidence"]):
            problems.append(f"{c['case_id']}: negative label needs 'negative' evidence")
        if lab["kasparro_status"] == "recommended" and not any(e["label"] == "recommendation" for e in c["evidence"]):
            problems.append(f"{c['case_id']}: recommended label needs 'recommendation' evidence")
    return problems
