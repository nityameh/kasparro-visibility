"""Visibility score, version scoring_v1. Pure arithmetic: no model, no I/O.

Scale: 0-100 per response. Components (weight = points available):

  mention              25   1 if the answer's prose names Kasparro
  recommendation       35   1 if presented as a suitable option (needs verified evidence)
  position             15   rank 1 -> 1.0, then -0.2 per place, floor 0   [only if a rank was verified]
  no_negative_framing  15   1 if not characterised negatively, 0 if it is [only if Kasparro is mentioned]
  own_domain_cited     10   1 if any returned citation points at kasparro.com (support NOT inspected)

Uncertainty handling: a component that cannot be observed is EXCLUDED, not scored as zero, and the
score is rescaled over the observable weight:  score = 100 * earned / observable_weight.
`coverage` = observable_weight / 100 is stored beside every score so partly-observed scores are
visibly weaker. Position is unobservable unless a numbered list item was verified; sentiment is
unobservable when Kasparro is absent.

A failed or skipped analysis has NO score at all (score=None). It is never a zero.
"""
from __future__ import annotations

from dataclasses import dataclass

SCORING_VERSION = "scoring_v1"
WEIGHTS = {"mention": 25, "recommendation": 35, "position": 15, "no_negative_framing": 15, "own_domain_cited": 10}
assert sum(WEIGHTS.values()) == 100


@dataclass(frozen=True)
class ScoreInputs:
    status: str                 # absent | mentioned | recommended
    negative: bool
    rank: int | None
    own_domain_cited: bool


def position_value(rank: int) -> float:
    return max(0.0, 1.0 - 0.2 * (rank - 1))


def compute_score(x: ScoreInputs) -> dict:
    present = x.status != "absent"
    comps = {
        "mention": (True, 1.0 if present else 0.0),
        "recommendation": (True, 1.0 if x.status == "recommended" else 0.0),
        "position": (x.rank is not None, position_value(x.rank) if x.rank is not None else 0.0),
        "no_negative_framing": (present, 0.0 if x.negative else 1.0),
        "own_domain_cited": (True, 1.0 if x.own_domain_cited else 0.0),
    }
    rows, earned, observable = [], 0.0, 0.0
    for name, w in WEIGHTS.items():
        obs, val = comps[name]
        pts = w * val if obs else 0.0
        if obs:
            earned += pts
            observable += w
        rows.append({"component": name, "weight": w, "observable": obs,
                     "value": round(val, 3) if obs else None, "points": round(pts, 2) if obs else None})
    score = round(100.0 * earned / observable, 1)
    return {"score": score, "coverage": round(observable / 100.0, 2), "components": rows,
            "scoring_version": SCORING_VERSION}
