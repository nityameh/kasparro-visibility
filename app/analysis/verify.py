"""Verifier: the model proposes, deterministic code decides what is accepted.

Principles
* Presence is decided by text rules, not by the model. The model cannot make Kasparro "appear".
* A claim is credited only if its evidence quote exists verbatim in the answer prose
  (whitespace/non-ASCII tolerant, see rules.locate_quote) AND sits near a Kasparro mention.
* Unsupported claims are removed and flagged, never silently kept and never silently "fixed" upward.
* A model that contradicts a deterministic fact (says absent when the name is in the prose) is never
  guessed around: the pipeline re-asks ONCE with the contradiction spelled out (verify_v2), and if the
  model still contradicts the text the response FAILS visibly. The code never edits the label itself,
  because the model's other fields were produced under a belief the text disproves.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field

from .rules import Mention, body_end, find_lookalikes, find_mentions, locate_quote
from .schema import Extraction

VERIFIER_VERSION = "verify_v2"   # v2: presence contradiction gets one corrective re-ask; over-long evidence quotes are dropped, not fatal
NEAR_MENTION_CHARS = 500
AI_ENGINES = {"chatgpt", "gemini", "claude", "perplexity", "copilot", "google", "openai", "bing", "kasparro",
              "google ai mode", "ai mode", "gpt", "gpt-4", "gpt-5"}
_LIST_MARK = re.compile(r"(?:^|\n)[ \t]*(?:#\s*)?(\d{1,2})[.):][ \t]+$")


class VerificationFailure(Exception):
    pass


class PresenceContradiction(VerificationFailure):
    """The model said 'absent' but the answer's prose literally names the brand."""


@dataclass
class Verified:
    kasparro_status: str
    negative: bool
    recommendation_rank: int | None
    competitors: list[str]
    evidence: list[dict]
    flags: list[str] = field(default_factory=list)


def _near_a_mention(span: tuple[int, int], mentions: list[Mention]) -> bool:
    s, e = span
    return any(s - NEAR_MENTION_CHARS <= m.start and m.end <= e + NEAR_MENTION_CHARS for m in mentions)


def _ev(label: str, quote: str, span: tuple[int, int], source: str) -> dict:
    return {"label": label, "quote": quote, "start": span[0], "end": span[1], "source": source}


def verify(answer: str, ex: Extraction) -> Verified:
    end = body_end(answer)
    body = answer[:end]
    mentions = find_mentions(answer)
    flags: list[str] = []
    if ex._dropped_evidence:
        flags.append(f"evidence_dropped_too_long:{ex._dropped_evidence}")

    # competitors: must literally appear in the prose, and not be an AI engine or the brand
    competitors = []
    for name in ex.competitors:
        if name.lower() in AI_ENGINES:
            flags.append(f"competitor_dropped_not_a_competitor:{name}")
        elif re.search(r"(?<!\w)" + re.escape(name) + r"(?!\w)", body, re.IGNORECASE):
            competitors.append(name)
        else:
            flags.append(f"competitor_unverified:{name}")

    lookalikes = find_lookalikes(answer)
    if lookalikes:
        flags.append("lookalike_names_present:" + ",".join(lookalikes))

    if not mentions:
        if ex.kasparro_status != "absent" or ex.negative or ex.recommendation_rank:
            flags.append("model_claimed_presence_unsupported")
        return Verified("absent", False, None, competitors, [], flags)

    if ex.kasparro_status == "absent":
        raise PresenceContradiction(
            f"model said absent but {len(mentions)} literal mention(s) of the brand exist in the answer prose")

    # mention evidence is code-derived (exact by construction)
    evidence = [_ev("mention", m.sentence, (m.sentence_start, m.sentence_start + len(m.sentence)), "rules")
                for m in mentions[:3]]

    def accept(label: str) -> dict | None:
        for item in ex.evidence:
            if item.label != label:
                continue
            span = locate_quote(body, item.quote)
            if span is None:
                flags.append(f"evidence_not_found:{label}")
                continue
            if not _near_a_mention(span, mentions):
                flags.append(f"evidence_not_near_mention:{label}")
                continue
            return _ev(label, answer[span[0]:span[1]], span, "model_verified")
        return None

    status = ex.kasparro_status
    if status == "recommended":
        rec = accept("recommendation")
        if rec:
            evidence.append(rec)
        else:
            status = "mentioned"
            flags.append("recommendation_unsupported_downgraded")

    negative = ex.negative
    if negative:
        neg = accept("negative")
        if neg:
            evidence.append(neg)
        else:
            negative = False
            flags.append("negative_unsupported_dropped")

    rank = ex.recommendation_rank
    if rank is not None:
        pos = accept("position")
        ok = False
        if pos:
            # the number must be the list marker immediately before the item that names Kasparro
            m_in = next((m for m in mentions if pos["start"] <= m.start < pos["end"]), None)
            if m_in:
                line_start = answer.rfind("\n", 0, m_in.start) + 1
                mark = _LIST_MARK.search("\n" + answer[line_start:m_in.start].rstrip("*_ ") + " ")
                ok = bool(mark) and int(mark.group(1)) == rank
            if ok:
                evidence.append(pos)
        if not ok:
            rank = None
            flags.append("rank_unsupported_dropped")
    return Verified(status, negative, rank, competitors, evidence, flags)
