"""Keyless replay: serves previously recorded real-model outputs from a JSONL file.

A request with no recording FAILS (non-retryable). It is never answered with a made-up
result. RecordingProvider wraps a live provider to create the recordings.
"""
from __future__ import annotations

import json
import threading
from pathlib import Path

from .base import LLMProvider, LLMRequest, LLMResponse, ProviderError


def load_recordings(path: Path) -> dict[str, dict]:
    out: dict[str, dict] = {}
    if not path.is_file():
        return out
    for line in path.read_text(encoding="utf-8").splitlines():
        if line.strip():
            rec = json.loads(line)
            out[rec["key"]] = rec
    return out


class ReplayProvider(LLMProvider):
    mode = "replay"

    def __init__(self, path: str | Path):
        self.path = Path(path)
        self._recs = load_recordings(self.path)
        models = {r.get("model") for r in self._recs.values()}
        self.model = f"{', '.join(sorted(m for m in models if m))} (recorded)" if models else None

    def complete(self, req: LLMRequest) -> LLMResponse:
        rec = self._recs.get(req.key)
        if rec is None:
            raise ProviderError("error", f"no recording for request key {req.key[:12]}…", retryable=False)
        return LLMResponse(text=rec["text"], latency_ms=0, model=self.model)


class RecordingProvider(LLMProvider):
    """Pass-through that appends each successful live output to the recordings file."""

    def __init__(self, inner: LLMProvider, path: str | Path):
        self.inner = inner
        self.mode = inner.mode
        self.model = inner.model
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.Lock()
        self._seen = set(load_recordings(self.path))

    def complete(self, req: LLMRequest) -> LLMResponse:
        resp = self.inner.complete(req)
        if resp.text and req.key not in self._seen:
            rec = {"key": req.key, "text": resp.text, "model": resp.model, "recorded_mode": self.inner.mode,
                   "latency_ms": resp.latency_ms}
            with self._lock, self.path.open("a", encoding="utf-8") as fh:
                fh.write(json.dumps(rec, ensure_ascii=False) + "\n")
            self._seen.add(req.key)
        return resp
