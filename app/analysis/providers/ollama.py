"""Real local-model adapter (Ollama). Switch to it with LLM_MODE=live_local.

Bounded: request timeout, output token cap, temperature 0. Uses schema-constrained decoding
(`format`), which guarantees the output SHAPE only; correctness is checked by the verifier.

Context-window guard: Ollama silently truncates a prompt that exceeds num_ctx. We set an
explicit num_ctx and refuse the response if the prompt filled the window, because a
truncated answer would be classified on partial text without anyone knowing.
"""
from __future__ import annotations

import time

import httpx

from .base import LLMProvider, LLMRequest, LLMResponse, ProviderError

NUM_CTX = 8192


class OllamaProvider(LLMProvider):
    mode = "live_local"

    def __init__(self, base_url: str, model: str, client: httpx.Client | None = None):
        self.base_url = base_url.rstrip("/")
        self.model = model
        self._client = client or httpx.Client()

    def complete(self, req: LLMRequest) -> LLMResponse:
        body = {
            "model": self.model,
            "stream": False,
            "format": req.schema,
            "options": {"temperature": 0, "num_predict": req.max_output_tokens, "num_ctx": NUM_CTX},
            "messages": [
                {"role": "system", "content": req.system},
                {"role": "user", "content": req.user},
            ],
        }
        t0 = time.monotonic()
        try:
            r = self._client.post(f"{self.base_url}/api/chat", json=body, timeout=req.timeout_s)
        except httpx.TimeoutException as exc:
            raise ProviderError("timeout", f"no response within {req.timeout_s}s", True) from exc
        except httpx.TransportError as exc:
            raise ProviderError("error", f"transport error: {type(exc).__name__}", True) from exc
        latency = int((time.monotonic() - t0) * 1000)
        if r.status_code >= 500:
            raise ProviderError("error", f"server error {r.status_code}", True)
        if r.status_code != 200:
            raise ProviderError("error", f"HTTP {r.status_code}: {r.text[:200]}", False)
        try:
            data = r.json()
        except ValueError as exc:
            raise ProviderError("malformed", "response envelope is not JSON", True) from exc
        used = data.get("prompt_eval_count")
        if isinstance(used, int) and used >= NUM_CTX - 8:
            raise ProviderError("invalid", f"prompt filled the {NUM_CTX}-token context window (truncated)", False)
        content = (data.get("message") or {}).get("content")
        return LLMResponse(text=content, latency_ms=latency, model=self.model)
