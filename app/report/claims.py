"""Machine check of the numbers a diagnostic states.

A diagnostic may attach `claims` (engine x scope x measure = numerator / denominator). Each is recomputed from the
report's COMPUTED aggregates (built from stored results, not editable through the API), so a typo, a stale number
or an invented one is caught before review. This checks arithmetic and provenance only. It cannot tell whether the
excerpt truly supports the interpretation, nor whether an explanation is right: that stays with the human reviewer.
"""
from __future__ import annotations

_FIELD = {"present": "present", "recommended": "recommended", "negative": "negative",
          "own_domain_cited": "own_domain_cited", "lookalike_named": "wrong_entity_lookalike"}


def actual(cells: dict, engine: str, scope: str, measure: str) -> tuple[int, int] | None:
    cell = cells.get(f"{engine}/{scope}")
    if cell is None:
        return None
    den = cell["denominator_for_rates"]
    num = den - cell["present"] if measure == "absent" else cell[_FIELD[measure]]
    return num, den


def check_claims(content: dict) -> list[dict]:
    cells = content.get("aggregates", {}).get("cells", {})
    problems = []
    for di, d in enumerate(content.get("diagnostics", [])):
        for ci, c in enumerate(d.get("claims", [])):
            path = f"diagnostics[{di}].claims[{ci}]"
            got = actual(cells, c["engine"], c["scope"], c["measure"])
            if got is None:
                problems.append({"field": path, "problem": f"no computed cell for {c['engine']}/{c['scope']}"})
            elif (c["numerator"], c["denominator"]) != got:
                problems.append({"field": path, "problem": (
                    f"claims {c['measure']} = {c['numerator']}/{c['denominator']} for {c['engine']}/{c['scope']}, "
                    f"but the computed result is {got[0]}/{got[1]}")})
    return problems
