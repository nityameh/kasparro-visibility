"""Call a provider and return a validated Extraction, or an explicit failure.

Bounds: at most 1 + max_retries attempts, output size cap, per-call timeout (set on the request).
Retry policy: transport/timeout errors and bad output (empty, malformed, schema-invalid) are
retried; a provider error marked non-retryable (e.g. no replay recording, truncated prompt) stops
immediately. After the final attempt the result is a FAILURE with a reason. Nothing is guessed.

Every attempt is returned so it can be written to model_calls (billing/latency trace).
"""
from __future__ import annotations

import json
import time
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Callable

from pydantic import ValidationError

from .providers.base import LLMProvider, LLMRequest, ProviderError
from .schema import MAX_QUOTE_CHARS, Extraction

MAX_OUTPUT_CHARS = 20_000


@dataclass
class Attempt:
    attempt: int
    outcome: str                      # ok | timeout | empty | malformed | invalid | error
    error_detail: str | None
    output_chars: int | None
    latency_ms: int | None
    started_at: str


@dataclass
class StructuredResult:
    value: Extraction | None
    attempts: list[Attempt] = field(default_factory=list)
    failure_reason: str | None = None
    model: str | None = None

    @property
    def ok(self) -> bool:
        return self.value is not None


def parse_extraction(text: str | None) -> Extraction:
    """Raise ValueError (with the outcome label first) on anything unusable."""
    if text is None or not text.strip():
        raise ValueError("empty|model returned no content")
    if len(text) > MAX_OUTPUT_CHARS:
        raise ValueError(f"invalid|output exceeds {MAX_OUTPUT_CHARS} characters")
    try:
        data = json.loads(text)
    except json.JSONDecodeError as exc:
        raise ValueError(f"malformed|not valid JSON: {exc.msg}") from exc
    # An over-long evidence quote is a presentation fault, not a reason to discard the whole labelling.
    # Drop just that item (the verifier then simply has less support and downgrades conservatively) and say so.
    dropped = 0
    if isinstance(data, dict) and isinstance(data.get("evidence"), list):
        kept = [e for e in data["evidence"]
                if not (isinstance(e, dict) and isinstance(e.get("quote"), str) and len(e["quote"]) > MAX_QUOTE_CHARS)]
        dropped = len(data["evidence"]) - len(kept)
        data = {**data, "evidence": kept}
    try:
        ex = Extraction.model_validate(data)
        ex._dropped_evidence = dropped
        return ex
    except ValidationError as exc:
        first = exc.errors()[0]
        raise ValueError(f"invalid|schema violation at {'.'.join(map(str, first['loc']))}: {first['msg']}") from exc


def run_structured(provider: LLMProvider, req: LLMRequest, max_retries: int,
                   sleep: Callable[[float], None] = time.sleep, backoff_s: float = 0.5) -> StructuredResult:
    result = StructuredResult(value=None)
    total = 1 + max(0, max_retries)
    last = "no attempt made"
    for n in range(1, total + 1):
        started = datetime.now(timezone.utc).isoformat()
        try:
            resp = provider.complete(req)
        except ProviderError as exc:
            result.attempts.append(Attempt(n, exc.outcome, exc.detail[:300], None, None, started))
            last = f"{exc.outcome}: {exc.detail}"
            if not exc.retryable:
                break
        else:
            result.model = resp.model
            try:
                value = parse_extraction(resp.text)
            except ValueError as exc:
                outcome, _, detail = str(exc).partition("|")
                result.attempts.append(Attempt(n, outcome, detail[:300], len(resp.text or ""), resp.latency_ms, started))
                last = f"{outcome}: {detail}"
            else:
                result.attempts.append(Attempt(n, "ok", None, len(resp.text or ""), resp.latency_ms, started))
                result.value = value
                return result
        if n < total:
            sleep(backoff_s * (2 ** (n - 1)))
    result.failure_reason = f"{last} (after {len(result.attempts)} attempt(s))"
    return result
