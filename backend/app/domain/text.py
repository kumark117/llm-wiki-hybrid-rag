"""Small text helpers shared by fakes, retrieval and checks."""
from __future__ import annotations

import hashlib
import re
from typing import Any

_WORD = re.compile(r"[A-Za-z0-9_]+")
_CAMEL = re.compile(r"[A-Z]?[a-z]+|[A-Z]+(?![a-z])|\d+")
STOP = frozenset("the a an of to in is it and or for on with how what why where does do are be this that as by at from".split())


def tokenize(text: str) -> list[str]:
    """Lower-case terms; identifiers also contribute their camelCase / snake_case parts."""
    out: list[str] = []
    for w in _WORD.findall(text):
        lw = w.lower()
        if lw not in STOP:
            out.append(lw)
        parts = [p.lower() for p in _CAMEL.findall(w.replace("_", " "))]
        if len(parts) > 1:
            out.extend(p for p in parts if p not in STOP)
    return out


def sha256(text: str) -> str:
    """Hex SHA-256 of text."""
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def normalize(text: str) -> str:
    """Lower-case, collapse whitespace and punctuation (for containment checks)."""
    return " ".join(re.sub(r"[^a-z0-9]+", " ", text.lower()).split())


def extract_json(text: str) -> Any:
    """Parse JSON from a model reply that may wrap it in a code fence or add a sentence before or after it.

    Real models do this often; fakes return bare JSON. Raises ``ValueError`` when no valid JSON array or object is found.
    """
    import json  # noqa: PLC0415

    t = text.strip()
    fence = re.search(r"```(?:json)?\s*(.*?)```", t, re.DOTALL | re.IGNORECASE)
    if fence:
        t = fence.group(1).strip()
    try:
        return json.loads(t)
    except ValueError:
        pass
    for open_c, close_c in (("[", "]"), ("{", "}")):
        a, b = t.find(open_c), t.rfind(close_c)
        if 0 <= a < b:
            try:
                return json.loads(t[a:b + 1])
            except ValueError:
                continue
    raise ValueError("no JSON found in the model reply")
