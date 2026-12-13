"""Small text helpers shared by fakes, retrieval and checks."""
from __future__ import annotations

import hashlib
import re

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
