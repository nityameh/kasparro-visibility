"""Scripted provider for controlled failure tests (mirrors fixtures/failure_scenarios.json).

Each call consumes the next step of the script; when the script runs out the last step repeats.
Steps: "timeout" | "error" | "fatal" | "empty" | "malformed" | ("ok", text)
These are CONTROLLED test conditions, not observed provider behaviour.
"""
from __future__ import annotations

from typing import Sequence

from .base import LLMProvider, LLMRequest, LLMResponse, ProviderError


class FaultProvider(LLMProvider):
    mode = "stub"
    model = "fault-injector"

    def __init__(self, script: Sequence):
        if not script:
            raise ValueError("script must not be empty")
        self.script = list(script)
        self.calls = 0

    def complete(self, req: LLMRequest) -> LLMResponse:
        step = self.script[min(self.calls, len(self.script) - 1)]
        self.calls += 1
        if step == "timeout":
            raise ProviderError("timeout", "scripted timeout", retryable=True)
        if step == "error":
            raise ProviderError("error", "scripted transient error", retryable=True)
        if step == "fatal":
            raise ProviderError("error", "scripted non-retryable error", retryable=False)
        if step == "empty":
            return LLMResponse(text=None, latency_ms=1, model=self.model)
        if step == "malformed":
            return LLMResponse(text="{this is: not json", latency_ms=1, model=self.model)
        kind, text = step
        assert kind == "ok"
        return LLMResponse(text=text, latency_ms=1, model=self.model)
