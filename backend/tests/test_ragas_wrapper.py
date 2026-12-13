"""The judge-wrapper evaluator parses strict JSON and never invents reference-based scores."""
from app.adapters.ragas_adapter import JudgeWrapperEvaluator, parse_score


class ScriptedJudge:
    def __init__(self, replies):
        self.replies, self.prompts = list(replies), []

    async def judge(self, prompt, *, schema_hint=""):
        self.prompts.append(prompt)
        return self.replies.pop(0)


def test_parse_score():
    assert parse_score('noise {"score": 0.5} more') == 0.5
    assert parse_score("no json") is None
    assert parse_score('{"score": 7}') is None
    assert parse_score('{"score": "abc"}') is None


async def test_reference_metrics_not_applicable_without_reference():
    j = ScriptedJudge(['{"score": 0.9}'])
    out = await JudgeWrapperEvaluator(j).score({"question": "q", "answer": "a", "contexts": ["c"]},
                                                ["faithfulness", "context_recall", "answer_correctness"])
    assert out == {"faithfulness": 0.9, "context_recall": None, "answer_correctness": None}
    assert len(j.prompts) == 1  # no paid call for a metric that cannot apply
