"""Per-response analysis: rules -> model -> verifier -> score. No database access here.

analyse_one never raises for a bad record: it returns status ok | failed | skipped with a reason,
so one bad response cannot erase the others. A failed analysis carries no score.
"""
from __future__ import annotations

import hashlib
import json
import re
from dataclasses import dataclass

from .extraction import build_repair_request, build_request
from .providers.base import LLMProvider
from .providers.stub import COMPETITOR_LEXICON
from .rules import body_end, find_lookalikes, find_mentions, own_domain_cited
from .schema import PROMPT_VERSION
from .scoring import SCORING_VERSION, ScoreInputs, compute_score
from .structured import Attempt, run_structured
from .verify import VERIFIER_VERSION, PresenceContradiction, VerificationFailure, verify

MODEL_PARAMS = {"temperature": 0, "num_ctx": 8192}


@dataclass(frozen=True)
class AnalysisConfig:
    """Everything that changes what a result means. Hash = identity for reuse vs recompute.

    Operational knobs (timeout, retry count) are deliberately excluded: they change how hard we
    try, not what a successful result is.
    """
    execution_mode: str
    model: str | None
    prompt_version: str = PROMPT_VERSION
    scoring_version: str = SCORING_VERSION
    verifier_version: str = VERIFIER_VERSION
    # When the text rules find no mention, "absent" is exact: skip the model call (saves minutes per answer
    # on a CPU-only machine). Trade-off: competitors for those answers come from a small lexicon only.
    skip_model_when_absent: bool = False

    def as_dict(self) -> dict:
        return {"execution_mode": self.execution_mode, "model": self.model, "prompt_version": self.prompt_version,
                "scoring_version": self.scoring_version, "verifier_version": self.verifier_version,
                "skip_model_when_absent": self.skip_model_when_absent, "model_params": MODEL_PARAMS}

    @classmethod
    def from_dict(cls, d: dict) -> "AnalysisConfig":
        """Rebuild from stored config_json. Missing keys take defaults, so older runs keep their hash."""
        return cls(d["execution_mode"], d.get("model"), d.get("prompt_version", PROMPT_VERSION),
                   d.get("scoring_version", SCORING_VERSION), d.get("verifier_version", VERIFIER_VERSION),
                   bool(d.get("skip_model_when_absent", False)))

    def hash(self) -> str:
        canon = json.dumps(self.as_dict(), sort_keys=True, separators=(",", ":"))
        return hashlib.sha256(canon.encode()).hexdigest()[:32]


@dataclass
class Outcome:
    result: dict
    attempts: list[Attempt]


def _failed(cfg, status: str, reason: str, attempts: list[Attempt], model: str | None) -> Outcome:
    latency = sum(a.latency_ms or 0 for a in attempts)
    return Outcome({"status": status, "execution_mode": cfg.execution_mode, "model": model or cfg.model,
                    "prompt_version": cfg.prompt_version, "scoring_version": cfg.scoring_version,
                    "failure_reason": reason, "score": None, "latency_ms": latency}, attempts)


def analyse_one(response: dict, question: str, citations: list[dict], provider: LLMProvider, cfg: AnalysisConfig,
                *, max_retries: int, timeout_s: float, max_output_tokens: int, sleep=None) -> Outcome:
    try:
        if response["capture_status"] != "captured":
            return _failed(cfg, "skipped", f"capture_status is {response['capture_status']!r}, not 'captured'", [], None)
        answer = response["answer_text"]
        if cfg.skip_model_when_absent and not find_mentions(answer):
            return _absent_by_rules(answer, citations, cfg)
        req = build_request(answer, question, max_output_tokens=max_output_tokens, timeout_s=timeout_s)
        kw = {"sleep": sleep} if sleep else {}
        sr = run_structured(provider, req, max_retries, **kw)
        if not sr.ok:
            return _failed(cfg, "failed", sr.failure_reason or "model step failed", sr.attempts, sr.model)
        attempts = list(sr.attempts)
        repaired = False
        try:
            try:
                v = verify(answer, sr.value)
            except PresenceContradiction:
                # the text proves the model wrong: ask once more with the contradiction spelled out
                sr2 = run_structured(provider, build_repair_request(req, sr.value.kasparro_status), max_retries, **kw)
                base = len(attempts)
                attempts += [Attempt(base + a.attempt, a.outcome, a.error_detail, a.output_chars, a.latency_ms,
                                     a.started_at) for a in sr2.attempts]
                if not sr2.ok:
                    return _failed(cfg, "failed", f"repair attempt failed: {sr2.failure_reason}", attempts, sr2.model)
                sr, repaired = sr2, True
                v = verify(answer, sr.value)
        except VerificationFailure as exc:
            suffix = " (after one corrective re-ask)" if repaired else ""
            return _failed(cfg, "failed", f"verifier: {exc}{suffix}", attempts, sr.model)
        cited = own_domain_cited(citations)
        sc = compute_score(ScoreInputs(v.kasparro_status, v.negative, v.recommendation_rank, cited))
        flags = list(v.flags)
        if repaired:
            flags.append("repaired_after_presence_contradiction")
        if sc["coverage"] < 1:
            flags.append("score_partial_coverage")
        return Outcome({
            "status": "ok", "execution_mode": cfg.execution_mode, "model": sr.model or cfg.model,
            "prompt_version": cfg.prompt_version, "scoring_version": cfg.scoring_version,
            "kasparro_status": v.kasparro_status, "negative": int(v.negative),
            "recommendation_rank": v.recommendation_rank, "competitors": v.competitors,
            "own_domain_cited": int(cited), "components": sc["components"], "score": sc["score"],
            "score_coverage": sc["coverage"], "flags": flags, "evidence": v.evidence, "failure_reason": None,
            "latency_ms": sum(a.latency_ms or 0 for a in attempts),
        }, attempts)
    except Exception as exc:  # noqa: BLE001 - isolate one bad record from the rest of the run
        return _failed(cfg, "failed", f"unexpected error: {type(exc).__name__}: {str(exc)[:200]}", [], None)


def _absent_by_rules(answer: str, citations: list[dict], cfg: AnalysisConfig) -> Outcome:
    """Exact 'absent' decided by text rules alone. No model call, so no model_calls rows and no latency."""
    body = answer[:body_end(answer)]
    competitors = [c for c in COMPETITOR_LEXICON if re.search(r"\b" + re.escape(c) + r"\b", body)]
    cited = own_domain_cited(citations)
    sc = compute_score(ScoreInputs("absent", False, None, cited))
    flags = ["absent_decided_by_rules_no_model_call", "competitors_lexicon_only", "score_partial_coverage"]
    flags += [f"lookalike_names_present:{n}" for n in find_lookalikes(answer)]
    return Outcome({
        "status": "ok", "execution_mode": cfg.execution_mode, "model": "none (rules only)",
        "prompt_version": cfg.prompt_version, "scoring_version": cfg.scoring_version,
        "kasparro_status": "absent", "negative": 0, "recommendation_rank": None, "competitors": competitors,
        "own_domain_cited": int(cited), "components": sc["components"], "score": sc["score"],
        "score_coverage": sc["coverage"], "flags": flags, "evidence": [], "failure_reason": None, "latency_ms": 0,
    }, [])
