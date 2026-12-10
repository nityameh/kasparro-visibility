"""Deterministic rule-based baseline. Also the "simple baseline" in the evaluation.

Keyword cues around a mention decide recommended/negative. It is deliberately naive:
it cannot read tone beyond its cue lists. It emits the SAME JSON contract as the LLM so
both flow through the identical verifier and scorer.
"""
from __future__ import annotations

import json
import re

from app.analysis.rules import body_end, find_mentions

from .base import LLMProvider, LLMRequest, LLMResponse

_REC = re.compile(
    r"\b(recommend\w*|top pick|best (option|choice|fit|tool|platform)|great (option|choice|fit)|"
    r"good (option|choice|fit)|solid (option|choice)|worth (considering|trying|a look)|"
    r"strong (option|choice|contender)|ideal for|well[- ]suited)\b", re.IGNORECASE)
_NEG = re.compile(
    r"\b(not (a )?(widely )?(recogni[sz]ed|established|well[- ]known|proven)|no (public |independent |verified )?"
    r"(evidence|reviews?|track record|case studies)|unproven|scam|avoid|cannot verify|can'?t verify|"
    r"limited (public )?(evidence|information)|lacks?|doesn'?t appear|little[- ]known)\b", re.IGNORECASE)
_RANK = re.compile(r"^[ \t]*(\d{1,2})[.)][ \t]+[^\n]*kasparro", re.IGNORECASE | re.MULTILINE)

# Small public lexicon of AI-visibility tools, for the baseline only.
COMPETITOR_LEXICON = (
    "Profound", "Semrush", "Ahrefs", "Otterly", "Peec AI", "AthenaHQ", "Scrunch", "Similarweb",
    "BrightEdge", "Conductor", "Writesonic", "Goodie", "Rankscale", "Evertune", "Bluefish", "Brandwatch",
    "Moz", "Surfer",
)


def classify(answer: str) -> dict:
    end = body_end(answer)
    body = answer[:end]
    mentions = find_mentions(answer)
    competitors = [c for c in COMPETITOR_LEXICON if re.search(r"\b" + re.escape(c) + r"\b", body)]
    if not mentions:
        return {"kasparro_status": "absent", "negative": False, "recommendation_rank": None,
                "competitors": competitors, "evidence": []}
    evidence = [{"label": "mention", "quote": mentions[0].sentence[:480]}]
    rec_hit = neg_hit = None
    for m in mentions:
        window = body[m.sentence_start:min(m.end + 250, end)]
        r, n = _REC.search(window), _NEG.search(window)
        if r and not rec_hit:
            rec_hit = m.sentence[:480]
        if n and not neg_hit:
            neg_hit = m.sentence[:480]
    if neg_hit:
        evidence.append({"label": "negative", "quote": neg_hit})
    recommended = bool(rec_hit) and not neg_hit
    if recommended:
        evidence.append({"label": "recommendation", "quote": rec_hit})
    rk = _RANK.search(body)
    return {"kasparro_status": "recommended" if recommended else "mentioned", "negative": bool(neg_hit),
            "recommendation_rank": int(rk.group(1)) if rk else None, "competitors": competitors,
            "evidence": evidence}


class StubProvider(LLMProvider):
    mode = "stub"
    model = "rule-baseline-v1"

    def complete(self, req: LLMRequest) -> LLMResponse:
        return LLMResponse(text=json.dumps(classify(req.payload["answer_text"])), latency_ms=0, model=self.model)
