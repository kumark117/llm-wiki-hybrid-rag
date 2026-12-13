"""Token counting. A rough estimate (about four characters per token) is enough for budgeting."""
from __future__ import annotations


def count_tokens(text: str) -> int:
    """Estimate the token count of ``text`` (ceil of chars/4, minimum 1 for non-empty text)."""
    return 0 if not text else max(1, (len(text) + 3) // 4)
