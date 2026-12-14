"""Evaluator port implementations: a judge-prompt wrapper (design §9.2 fallback) and a RAGAS adapter.

UNVERIFIED against live services. The wrapper asks the judge model for strict JSON per metric, so it does not depend on
RAGAS's handling of Claude parameters. ``RagasEvaluator`` tries the pinned ragas first and falls back to the wrapper.
"""
from __future__ import annotations

import json
import re
from collections.abc import Mapping, Sequence
from typing import Any

from app.domain.ports import JudgeModel

METRIC_PROMPTS = {
    "faithfulness": "What fraction of the claims in ANSWER is supported by CONTEXT? Reply JSON {\"score\": 0..1}.",
    "answer_relevancy": "How well does ANSWER address QUESTION? Reply JSON {\"score\": 0..1}.",
    "context_precision": "What fraction of CONTEXT passages is useful for answering QUESTION? Reply JSON {\"score\": 0..1}.",
    "context_recall": "What fraction of the statements in REFERENCE can be found in CONTEXT? Reply JSON {\"score\": 0..1}.",
    # v2: v1 ("how well does ANSWER agree with REFERENCE") scored correct but longer answers about 0.2; extra correct detail must not cost points.
    "answer_correctness": ("What fraction of the facts in REFERENCE does ANSWER state correctly? Extra correct detail in ANSWER is fine and must NOT "
                           "lower the score; only missing or contradicted REFERENCE facts do. Reply JSON {\"score\": 0..1}."),
}
NEEDS_REFERENCE = {"context_recall", "answer_correctness"}


class JudgeWrapperEvaluator:
    """Scores metrics with one judge call each and strict JSON parsing."""

    name, version = "judge-wrapper", "2"

    def __init__(self, judge: JudgeModel) -> None:
        self.judge = judge

    async def score(self, sample: Mapping[str, Any], metrics: Sequence[str]) -> dict[str, float | None]:
        out: dict[str, float | None] = {}
        for m in metrics:
            if m in NEEDS_REFERENCE and not sample.get("reference"):
                out[m] = None  # not applicable; never invented (EVAL-009)
                continue
            prompt = (f"{METRIC_PROMPTS[m]}\nQUESTION: {sample.get('question', '')}\nANSWER: {sample.get('answer', '')}\n"
                      f"REFERENCE: {sample.get('reference', '')}\nCONTEXT:\n" + "\n---\n".join(sample.get("contexts", [])))
            out[m] = parse_score(await self.judge.judge(prompt, schema_hint="\nReturn only JSON."))
        return out


def parse_score(raw: str) -> float | None:
    """Pull ``{"score": x}`` out of a judge reply; None if it cannot be parsed or is out of range."""
    m = re.search(r"\{.*?\}", raw, re.S)
    try:
        val = float(json.loads(m.group(0))["score"]) if m else None
    except (ValueError, KeyError, TypeError):
        return None
    return val if val is not None and 0.0 <= val <= 1.0 else None


class RagasEvaluator(JudgeWrapperEvaluator):
    """RAGAS adapter: raises ImportError if ragas is not installed (caller then uses the wrapper)."""

    name = "ragas"

    def __init__(self, judge: JudgeModel) -> None:
        super().__init__(judge)
        import ragas  # noqa: F401, PLC0415

        self.version = getattr(ragas, "__version__", "unknown")
