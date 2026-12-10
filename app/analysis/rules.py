"""Deterministic text rules. Exact, testable, no model involved.

What counts as a mention: the answer's own prose names the brand ("kasparro",
case-insensitive, which includes "Kasparro.com" written in prose). Excluded:
  * matches inside URLs (a link to kasparro.com is a citation, not the answer naming it)
  * matches in the trailing "[n] https://..." sources block that answer_text appends
"""
from __future__ import annotations

import re
from dataclasses import dataclass
from urllib.parse import urlparse

BRAND = "kasparro"
BRAND_DOMAIN = "kasparro.com"

_URL_RE = re.compile(r"https?://[^\s)\]>]+")
_SOURCES_START_RE = re.compile(r"\n[ \t]*\[1\][ \t]+https?://")
_BRAND_RE = re.compile(BRAND, re.IGNORECASE)
# Look-alike names seen in returned citations. Observation only (possible entity confusion).
_LOOKALIKE_RE = re.compile(r"\b(kaspr|gaspar[\s-]?ai|kasplo|kasparov)\b", re.IGNORECASE)

EXCERPT_RADIUS = 220


@dataclass(frozen=True)
class Mention:
    start: int
    end: int
    matched: str
    sentence: str          # the sentence containing the match (bounded)
    sentence_start: int


def body_end(text: str) -> int:
    """Index where the answer prose ends (start of the appended sources block, else len)."""
    m = _SOURCES_START_RE.search(text)
    return m.start() if m else len(text)


def _url_spans(text: str) -> list[tuple[int, int]]:
    return [m.span() for m in _URL_RE.finditer(text)]


def sentence_around(text: str, start: int, limit: int = 420) -> tuple[str, int]:
    """Sentence containing `start`, split on newlines and sentence punctuation; length-bounded."""
    lo = start
    while lo > 0 and text[lo - 1] not in "\n" and not (text[lo - 1] in ".!?" and text[lo:lo + 1] == " "):
        lo -= 1
        if start - lo > limit // 2:
            break
    hi = start
    while hi < len(text) and text[hi] != "\n" and not (text[hi] in ".!?" and text[hi + 1:hi + 2] in (" ", "\n", "")):
        hi += 1
        if hi - start > limit // 2:
            break
    hi = min(hi + 1, len(text))
    return text[lo:hi].strip(), lo + (len(text[lo:hi]) - len(text[lo:hi].lstrip()))


def find_mentions(text: str) -> list[Mention]:
    end_of_body = body_end(text)
    urls = _url_spans(text)
    out: list[Mention] = []
    for m in _BRAND_RE.finditer(text):
        if m.start() >= end_of_body:
            continue
        if any(a <= m.start() < b for a, b in urls):
            continue
        sent, sstart = sentence_around(text, m.start())
        out.append(Mention(m.start(), m.end(), m.group(0), sent, sstart))
    return out


def find_lookalikes(text: str) -> list[str]:
    end_of_body = body_end(text)
    urls = _url_spans(text)
    found = []
    for m in _LOOKALIKE_RE.finditer(text):
        if m.start() >= end_of_body or any(a <= m.start() < b for a, b in urls):
            continue
        found.append(m.group(0))
    return sorted(set(s.lower() for s in found))


def _domain_of(url: str, domain: str | None) -> str:
    d = (domain or "").strip().lower()
    if d:
        return d
    try:
        return (urlparse(url).hostname or "").lower()
    except ValueError:
        return ""


def is_own_domain(url: str, domain: str | None = None) -> bool:
    d = _domain_of(url, domain)
    return d == BRAND_DOMAIN or d.endswith("." + BRAND_DOMAIN)


def own_domain_cited(citations: list[dict]) -> bool:
    """True if any returned citation points at kasparro.com (observable; support is unverified)."""
    return any(is_own_domain(c.get("url", ""), c.get("domain")) for c in citations)


def locate_quote(text: str, quote: str) -> tuple[int, int] | None:
    """Find `quote` in `text`; return (start, end) in the ORIGINAL text, or None.

    Tries an exact match first. Fallback is tolerant only of whitespace differences and of
    non-ASCII characters (the source contains U+FFFD replacement characters where dashes or
    quotes were mangled). All ASCII content must still match exactly, case-sensitively.
    """
    quote = quote.strip()
    if not quote:
        return None
    i = text.find(quote)
    if i >= 0:
        return i, i + len(quote)
    parts = []
    for tok in quote.split():
        parts.append("".join(re.escape(ch) if ord(ch) < 128 else r"[^\x00-\x7f]" for ch in tok))
    if not parts:
        return None
    m = re.search(r"\s+".join(parts), text)
    return (m.start(), m.end()) if m else None
