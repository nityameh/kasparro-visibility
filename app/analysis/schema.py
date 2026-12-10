"""Contract for what the model must return. Validated by code; never trusted as-is."""
from __future__ import annotations

from typing import Literal, Optional

from pydantic import BaseModel, ConfigDict, Field, PrivateAttr, field_validator

PROMPT_VERSION = "extract_v1"
MAX_QUOTE_CHARS = 500
MAX_COMPETITORS = 25
MAX_EVIDENCE = 8

EvidenceLabel = Literal["mention", "recommendation", "negative", "position"]


class EvidenceItem(BaseModel):
    model_config = ConfigDict(extra="forbid")
    label: EvidenceLabel
    quote: str = Field(min_length=1, max_length=MAX_QUOTE_CHARS)


class Extraction(BaseModel):
    """Model output. status here is only a proposal: code re-derives presence from text."""
    model_config = ConfigDict(extra="forbid")
    kasparro_status: Literal["absent", "mentioned", "recommended"]
    negative: bool
    recommendation_rank: Optional[int] = Field(default=None, ge=1, le=50)
    competitors: list[str] = Field(default_factory=list, max_length=MAX_COMPETITORS)
    evidence: list[EvidenceItem] = Field(default_factory=list, max_length=MAX_EVIDENCE)
    # evidence items the parser discarded for being longer than MAX_QUOTE_CHARS (not part of the model's contract)
    _dropped_evidence: int = PrivateAttr(default=0)

    @field_validator("competitors")
    @classmethod
    def _clean_competitors(cls, v: list[str]) -> list[str]:
        out, seen = [], set()
        for name in v:
            name = name.strip()
            if not name or len(name) > 80 or name.lower() in seen:
                continue
            seen.add(name.lower())
            out.append(name)
        return out


# Hand-written JSON schema handed to the model runtime (flat; no $ref, which small models and
# constrained decoders handle less reliably). Kept in sync with Extraction by a test.
EXTRACTION_JSON_SCHEMA: dict = {
    "type": "object",
    "properties": {
        "kasparro_status": {"type": "string", "enum": ["absent", "mentioned", "recommended"]},
        "negative": {"type": "boolean"},
        "recommendation_rank": {"type": ["integer", "null"]},
        "competitors": {"type": "array", "items": {"type": "string"}},
        "evidence": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "label": {"type": "string", "enum": ["mention", "recommendation", "negative", "position"]},
                    "quote": {"type": "string"},
                },
                "required": ["label", "quote"],
            },
        },
    },
    "required": ["kasparro_status", "negative", "recommendation_rank", "competitors", "evidence"],
}
