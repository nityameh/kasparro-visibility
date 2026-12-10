from __future__ import annotations

from pathlib import Path

from app.config import Settings

from .base import LLMProvider, LLMRequest, LLMResponse, ProviderError  # noqa: F401
from .ollama import OllamaProvider
from .replay import RecordingProvider, ReplayProvider
from .stub import StubProvider

DEFAULT_REPLAY_PATH = Path("replay/recordings.jsonl")


def make_provider(settings: Settings, replay_path: Path = DEFAULT_REPLAY_PATH, record: bool = False) -> LLMProvider:
    """Select a provider by LLM_MODE: replay | stub | live_local.

    record=True wraps the live provider so its outputs can be replayed later without a model.
    live_hosted is intentionally not wired: it needs access approved by the hiring team.
    """
    mode = settings.llm_mode
    if mode == "stub":
        return StubProvider()
    if mode == "replay":
        return ReplayProvider(replay_path)
    if mode == "live_local":
        live = OllamaProvider(settings.ollama_url, settings.ollama_model)
        return RecordingProvider(live, replay_path) if record else live
    raise ValueError(f"unsupported LLM_MODE {mode!r} (expected replay | stub | live_local)")
