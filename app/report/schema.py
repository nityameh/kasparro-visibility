"""Report content contract.

Two kinds of fields:
  * COMPUTED (provenance, coverage, aggregates): produced by code from stored results. The edit API cannot
    change them, so a reviewer always sees numbers that trace to analysis results.
  * EDITABLE (title, summary, diagnostics, remedies): analyst-authored (or generated, then edited), bounded in
    size, and checked for evidence integrity before they can be submitted.
"""
from __future__ import annotations

import hashlib
import json
import re
from typing import Any, Literal, Optional

from pydantic import BaseModel, ConfigDict, Field, StringConstraints, field_validator, model_validator
from typing_extensions import Annotated

Text = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=1500)]
ShortText = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=200)]
MAX_FINDINGS = 5


class _Strict(BaseModel):
    model_config = ConfigDict(extra="forbid")


class EvidenceRef(_Strict):
    response_id: ShortText
    excerpt: Annotated[str, StringConstraints(strip_whitespace=True, min_length=3, max_length=600)]
    note: Optional[Annotated[str, StringConstraints(strip_whitespace=True, max_length=300)]] = None


CLAIM_MEASURES = ("present", "absent", "recommended", "negative", "own_domain_cited", "lookalike_named")


class Claim(_Strict):
    """A number a diagnostic relies on. Checked against the computed aggregates, never trusted as typed."""
    engine: Literal["all", "aimode", "chatgpt", "gemini"]
    scope: Annotated[str, StringConstraints(pattern=r"^(all|branded|unbranded|intent:[a-z_]+|branded_intent:[a-z_]+)$")]
    measure: Literal["present", "absent", "recommended", "negative", "own_domain_cited", "lookalike_named"]
    numerator: int = Field(ge=0)
    denominator: int = Field(ge=1)


class Diagnostic(_Strict):
    id: str = Field(pattern=r"^D\d{1,2}$")
    kind: Literal["win", "loss", "mixed"]
    title: ShortText
    recorded_pattern: Text           # what the data shows (observation)
    possible_explanation: Text       # hypothesis, labelled as such
    test_to_confirm: Text            # evidence that would test the hypothesis
    evidence: list[EvidenceRef] = Field(min_length=1, max_length=10)
    claims: list[Claim] = Field(default_factory=list, max_length=12)   # machine-checkable numbers behind recorded_pattern


class Remedy(_Strict):
    id: str = Field(pattern=r"^R\d{1,2}$")
    priority: int = Field(ge=1, le=MAX_FINDINGS)
    problem: Text
    supporting_diagnostics: list[str] = Field(min_length=1, max_length=MAX_FINDINGS)
    action: Text                     # an action OR an investigation
    expected_benefit: Text
    effort: Literal["low", "medium", "high"]
    uncertainty: Text
    validation_step: Text            # measurable

    @field_validator("supporting_diagnostics")
    @classmethod
    def _ids(cls, v: list[str]) -> list[str]:
        for d in v:
            if not re.fullmatch(r"D\d{1,2}", d):
                raise ValueError(f"bad diagnostic id {d!r}")
        return v


class ReportContent(_Strict):
    title: ShortText
    summary: Annotated[str, StringConstraints(strip_whitespace=True, max_length=3000)] = ""
    provenance: dict[str, Any]
    coverage: dict[str, Any]
    aggregates: dict[str, Any]
    diagnostics: list[Diagnostic] = Field(default_factory=list, max_length=MAX_FINDINGS)
    remedies: list[Remedy] = Field(default_factory=list, max_length=MAX_FINDINGS)

    @model_validator(mode="after")
    def _links(self) -> "ReportContent":
        ids = [d.id for d in self.diagnostics]
        if len(set(ids)) != len(ids):
            raise ValueError("duplicate diagnostic ids")
        rids = [r.id for r in self.remedies]
        if len(set(rids)) != len(rids):
            raise ValueError("duplicate remedy ids")
        prios = [r.priority for r in self.remedies]
        if len(set(prios)) != len(prios):
            raise ValueError("remedy priorities must be unique")
        for r in self.remedies:
            missing = [d for d in r.supporting_diagnostics if d not in ids]
            if missing:
                raise ValueError(f"remedy {r.id} cites unknown diagnostic(s) {missing}: remedies must follow from findings")
        return self


class ReportPatch(_Strict):
    """Only these fields are editable. Computed sections are not accepted here."""
    title: Optional[ShortText] = None
    summary: Optional[Annotated[str, StringConstraints(strip_whitespace=True, max_length=3000)]] = None
    diagnostics: Optional[list[Diagnostic]] = Field(default=None, max_length=MAX_FINDINGS)
    remedies: Optional[list[Remedy]] = Field(default=None, max_length=MAX_FINDINGS)


def canonical(obj: Any) -> str:
    return json.dumps(obj, sort_keys=True, ensure_ascii=False, separators=(",", ":"))


def content_hash(content: dict) -> str:
    return hashlib.sha256(canonical(content).encode("utf-8")).hexdigest()
