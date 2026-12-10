"""Provider interface. The only code allowed to talk to a model sits behind this.

Execution modes (stored on every result and trace so outputs are never mislabelled):
  live_local  - a real local model (Ollama)
  live_hosted - a real hosted model (adapter point; requires approved access, not used here)
  replay      - previously recorded real-model output, served from a file (keyless)
  stub        - deterministic rule-based classifier (baseline) or a scripted test double
Replay and stub demonstrate mechanics; they are NOT evidence of live-model quality.
"""
from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from typing import Any

MODES = ("live_local", "live_hosted", "replay", "stub")


@dataclass(frozen=True)
class LLMRequest:
    task: str                       # e.g. "extract"
    system: str
    user: str                       # fully rendered prompt (answer text fenced as data)
    schema: dict                    # JSON schema for constrained decoding
    key: str                        # stable identity of this request (replay lookup, dedup)
    payload: dict[str, Any] = field(default_factory=dict)   # structured inputs (used by the stub)
    max_output_tokens: int = 600
    timeout_s: float = 120.0


@dataclass
class LLMResponse:
    text: str | None
    latency_ms: int
    model: str | None = None


class ProviderError(Exception):
    """A provider-level failure. `outcome` maps to model_calls.outcome."""

    def __init__(self, outcome: str, detail: str, retryable: bool = True):
        super().__init__(f"{outcome}: {detail}")
        self.outcome = outcome
        self.detail = detail
        self.retryable = retryable


class LLMProvider(ABC):
    mode: str
    model: str | None = None

    @abstractmethod
    def complete(self, req: LLMRequest) -> LLMResponse: ...
