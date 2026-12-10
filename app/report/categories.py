"""Prompt categories, version category_v1: branded flag (computed) x intent (hand-assigned, data file).

Why a data file and not a model: 50 prompts is small enough to read, a hand assignment is reproducible and
reviewable line by line, and it keeps category noise out of the model-quality measurement. The limit is
disclosed in the file itself: one labeller, no inter-rater agreement. A prompt with no assignment is reported
as 'unmapped' (visible) rather than silently dropped.
"""
from __future__ import annotations

import json
from functools import lru_cache
from pathlib import Path

CATEGORY_FILE = Path(__file__).with_name("category_v1.json")
CATEGORY_VERSION = "category_v1"
UNMAPPED = "unmapped"


@lru_cache(maxsize=1)
def load() -> dict:
    doc = json.loads(CATEGORY_FILE.read_text(encoding="utf-8"))
    if doc["category_version"] != CATEGORY_VERSION:
        raise RuntimeError("category file version does not match code")
    bad = sorted(set(doc["assignments"].values()) - set(doc["intents"]))
    if bad:
        raise RuntimeError(f"assignments use undefined intents: {bad}")
    return doc


def is_branded(prompt_text: str) -> bool:
    return "kasparro" in prompt_text.lower()


def intent_of(prompt_id: str) -> str:
    return load()["assignments"].get(prompt_id, UNMAPPED)


def persist(conn, dataset_id: str, now_iso: str) -> int:
    """Store the assignments used for this dataset (idempotent). Returns rows newly inserted."""
    n = 0
    for r in conn.execute("SELECT prompt_id, text FROM prompts WHERE dataset_id=?", (dataset_id,)).fetchall():
        cur = conn.execute(
            "INSERT OR IGNORE INTO prompt_categories (dataset_id,prompt_id,category_version,branded,intent,rationale,"
            "execution_mode,model,created_at) VALUES (?,?,?,?,?,?,?,?,?)",
            (dataset_id, r["prompt_id"], CATEGORY_VERSION, int(is_branded(r["text"])), intent_of(r["prompt_id"]),
             load()["intents"].get(intent_of(r["prompt_id"])), "manual", None, now_iso))
        n += cur.rowcount
    return n
