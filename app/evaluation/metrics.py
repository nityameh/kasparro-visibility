"""Pure grading arithmetic. No model, no I/O: everything here is checkable by hand."""
from __future__ import annotations

import re

STATUSES = ("absent", "mentioned", "recommended")
FAILED = "FAILED"          # a failed analysis is never a correct label: it counts as a miss for the gold class


def prf(tp: int, fp: int, fn: int) -> dict:
    p = tp / (tp + fp) if tp + fp else None
    r = tp / (tp + fn) if tp + fn else None
    f = 2 * p * r / (p + r) if p and r else (0.0 if p is not None and r is not None else None)
    return {"tp": tp, "fp": fp, "fn": fn, "precision": p, "recall": r, "f1": f, "support": tp + fn}


def status_metrics(pairs: list[tuple[str, str]]) -> dict:
    """pairs = (gold, predicted); predicted may be FAILED. One-vs-rest per class plus accuracy and a confusion matrix."""
    per = {}
    for c in STATUSES:
        tp = sum(1 for g, p in pairs if g == c and p == c)
        fp = sum(1 for g, p in pairs if g != c and p == c)
        fn = sum(1 for g, p in pairs if g == c and p != c)
        per[c] = prf(tp, fp, fn)
    conf = {g: {p: 0 for p in (*STATUSES, FAILED)} for g in STATUSES}
    for g, p in pairs:
        conf[g][p] += 1
    n = len(pairs)
    return {"n": n, "accuracy": (sum(1 for g, p in pairs if g == p) / n) if n else None, "per_class": per, "confusion": conf}


def bool_metrics(pairs: list[tuple[bool, bool | None]]) -> dict:
    """Positive class = True. predicted None (failed) counts as a miss for a gold positive and is excluded as a false alarm."""
    tp = sum(1 for g, p in pairs if g and p is True)
    fp = sum(1 for g, p in pairs if not g and p is True)
    fn = sum(1 for g, p in pairs if g and p is not True)
    tn = sum(1 for g, p in pairs if not g and p is False)
    return {**prf(tp, fp, fn), "tn": tn, "n": len(pairs)}


def norm_name(s: str) -> str:
    return re.sub(r"[^a-z0-9]", "", s.lower())


def _same(a: str, b: str) -> bool:
    na, nb = norm_name(a), norm_name(b)
    if not na or not nb:
        return False
    return na == nb or (min(len(na), len(nb)) >= 4 and (na in nb or nb in na))


def match_competitors(pred: list[str], gold: list[str]) -> dict:
    """One-to-one greedy match, case/punctuation-insensitive, with substring tolerance ('Peec' ~ 'Peec AI')."""
    unused = list(gold)
    tp = 0
    for p in pred:
        hit = next((g for g in unused if _same(p, g)), None)
        if hit is not None:
            unused.remove(hit)
            tp += 1
    return {"tp": tp, "fp": len(pred) - tp, "fn": len(gold) - tp}


def competitor_metrics(rows: list[tuple[list[str], list[str] | None]]) -> dict:
    """Micro-averaged over cases. predicted None (failed analysis) = every gold competitor missed."""
    tp = fp = fn = 0
    for gold, pred in rows:
        if pred is None:
            fn += len(gold)
            continue
        m = match_competitors(pred, gold)
        tp, fp, fn = tp + m["tp"], fp + m["fp"], fn + m["fn"]
    return prf(tp, fp, fn)


def jaccard(a: list[str], b: list[str]) -> float:
    sa, sb = {norm_name(x) for x in a}, {norm_name(x) for x in b}
    return 1.0 if not sa and not sb else len(sa & sb) / len(sa | sb)
