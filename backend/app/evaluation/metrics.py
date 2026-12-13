"""Deterministic retrieval metrics (recall@k, MRR) and paired statistics with the EVAL-014 verdict rules (§9.4)."""
from __future__ import annotations

import random
from dataclasses import dataclass
from typing import Any

MIN_RECORDS = 30


def parse_ref(ref: str) -> tuple[str, str]:
    """``path::symbol`` or ``path#heading`` -> (path, symbol)."""
    for sep in ("::", "#"):
        if sep in ref:
            p, sym = ref.split(sep, 1)
            return p.strip(), sym.strip()
    return ref.strip(), ""


def hits_ref(item: dict[str, Any], ref: str) -> bool:
    """A ranked item (from a query result) matches a reference source by path, and by symbol/heading when given."""
    path, sym = parse_ref(ref)
    if item["source_type"] == "repository":
        return item["path"] == path and (not sym or sym.lower() in item["title"].lower())
    return path in item.get("cites", [])  # a Wiki passage counts when it cites that file


def retrieval_metrics(ranked: list[dict[str, Any]], refs: list[str], k: int = 10) -> dict[str, float | None]:
    """recall@k and MRR over the ranked list. None when the record has no reference sources."""
    if not refs:
        return {"recall_at_k": None, "mrr": None}
    top = ranked[:k]
    found = sum(1 for r in refs if any(hits_ref(i, r) for i in top))
    first = next((n for n, i in enumerate(ranked, 1) if any(hits_ref(i, r) for r in refs)), None)
    return {"recall_at_k": found / len(refs), "mrr": 1 / first if first else 0.0}


@dataclass
class Interval:
    mean: float
    lo: float
    hi: float
    n: int


def bootstrap(diffs: list[float], resamples: int = 2000, seed: int = 20261213) -> Interval:
    """Mean of paired differences with a bootstrap 95% interval (seeded, so reports are reproducible)."""
    if not diffs:
        return Interval(0.0, 0.0, 0.0, 0)
    rng = random.Random(seed)
    n = len(diffs)
    means = sorted(sum(rng.choice(diffs) for _ in range(n)) / n for _ in range(resamples))
    return Interval(sum(diffs) / n, means[int(0.025 * resamples)], means[int(0.975 * resamples) - 1], n)


def judge_recall(iv: Interval, target: float = 0.05) -> str:
    """Context recall: pass if mean >= +0.05 and the interval is above 0."""
    if iv.mean < target:
        return "fail"
    return "pass" if iv.lo > 0 else "inconclusive"


def judge_faithfulness(iv: Interval, floor: float = -0.02) -> str:
    """Faithfulness: pass if the interval is entirely >= -0.02; fail if the mean is below it."""
    if iv.mean < floor:
        return "fail"
    return "pass" if iv.lo >= floor else "inconclusive"


def overall(recall: str, faith: str, *, n_with_refs: int, hybrid_abstentions: int, vector_abstentions: int) -> tuple[str, list[str]]:
    """Combine: pass if both pass, fail if either fails, otherwise inconclusive. Too few records or extra abstentions stop a pass."""
    reasons: list[str] = []
    verdict = "pass" if recall == faith == "pass" else "fail" if "fail" in (recall, faith) else "inconclusive"
    if verdict == "pass" and n_with_refs < MIN_RECORDS:
        verdict, _ = "inconclusive", reasons.append(f"only {n_with_refs} records with reference answers; the target needs at least {MIN_RECORDS}")
    if verdict == "pass" and hybrid_abstentions > vector_abstentions:
        verdict, _ = "fail", reasons.append(f"hybrid abstained {hybrid_abstentions} times vs {vector_abstentions} for vector_only")
    return verdict, reasons
