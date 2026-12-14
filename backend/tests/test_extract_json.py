"""Real models wrap JSON in fences or prose; the parser must cope (found live with the Wiki plan call)."""
import pytest

from app.domain.text import extract_json


@pytest.mark.parametrize("reply", [
    '[{"slug": "a"}]',
    '```json\n[{"slug": "a"}]\n```',
    'Here is the plan:\n```\n[{"slug": "a"}]\n```\nHope that helps.',
    'Sure! [{"slug": "a"}] is the plan.',
])
def test_json_is_found_in_typical_model_replies(reply):
    assert extract_json(reply) == [{"slug": "a"}]


def test_no_json_raises_value_error():
    with pytest.raises(ValueError):
        extract_json("I cannot do that.")
