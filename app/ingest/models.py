"""Input record contracts (mapped from the pack's schemas/input_contract.json).

extra='allow' keeps unknown source fields instead of rejecting them; the verbatim
record is stored in raw_json either way. Missing metadata stays None: nothing is invented.
"""
from __future__ import annotations

from typing import Any, Literal, Optional

from pydantic import BaseModel, ConfigDict, field_validator

Engine = Literal["aimode", "chatgpt", "gemini"]


class _Base(BaseModel):
    model_config = ConfigDict(extra="allow", str_strip_whitespace=False)


def _non_blank(v: str) -> str:
    if not v.strip():
        raise ValueError("must not be blank")
    return v


class PromptIn(_Base):
    prompt_id: str
    run_id: str
    text: str

    _v = field_validator("prompt_id", "run_id", "text")(_non_blank)


class ResponseIn(_Base):
    response_id: str
    run_id: str
    prompt_id: str
    engine: Engine
    answer_text: str
    capture_status: str
    engine_name: Optional[str] = None
    model_version: Optional[str] = None
    answer_markdown: Optional[str] = None
    provider_timestamp: Optional[str] = None
    archive_stored_at: Optional[str] = None
    settings: dict[str, Any] = {}
    capture_route: Optional[str] = None
    provider_api_version: Optional[str] = None
    provider_task_id: Optional[str] = None

    _v = field_validator("response_id", "run_id", "prompt_id", "answer_text", "capture_status")(_non_blank)


class CitationIn(_Base):
    citation_id: str
    response_id: str
    prompt_id: str
    engine: Engine
    order: int
    citation_type: Literal["inline_hyperlink", "sources_panel"]
    url: str
    domain: Optional[str] = None
    title: Optional[str] = None
    source_name: Optional[str] = None
    publication_date: Optional[str] = None

    _v = field_validator("citation_id", "response_id", "prompt_id", "url")(_non_blank)

    @field_validator("order")
    @classmethod
    def _order_positive(cls, v: int) -> int:
        if v < 1:
            raise ValueError("order must be >= 1")
        return v
