"""One Redactor that runs before any sink (OBS-007, SEC-003)."""
from __future__ import annotations

import re
from collections.abc import Iterable
from typing import Any

KEY_SHAPED = [
    re.compile(r"sk-[A-Za-z0-9_\-]{16,}"),
    re.compile(r"pcsk_[A-Za-z0-9_\-]{16,}"),
    re.compile(r"pa-[A-Za-z0-9_\-]{20,}"),
    re.compile(r"AKIA[0-9A-Z]{16}"),
    re.compile(r"(?i)bearer\s+[A-Za-z0-9._\-]{12,}"),
    re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY-----"),
]
SENSITIVE_KEYS = re.compile(r"(?i)(authorization|api[_-]?key|password|secret|token|cookie)")
MASK = "[REDACTED]"


class Redactor:
    """Removes configured secret values, key-shaped strings and sensitive fields."""

    def __init__(self, secrets: Iterable[str] = ()) -> None:
        self._secrets = [s for s in secrets if s and len(s) >= 4]

    def add(self, value: str) -> None:
        """Register another secret value to mask."""
        if value and len(value) >= 4:
            self._secrets.append(value)

    def text(self, value: str) -> str:
        """Mask secrets inside a string."""
        for s in self._secrets:
            value = value.replace(s, MASK)
        for pat in KEY_SHAPED:
            value = pat.sub(MASK, value)
        return value

    def data(self, value: Any) -> Any:
        """Mask secrets in nested dicts, lists and strings."""
        if isinstance(value, str):
            return self.text(value)
        if isinstance(value, dict):
            return {k: (MASK if isinstance(k, str) and SENSITIVE_KEYS.search(k) else self.data(v)) for k, v in value.items()}
        if isinstance(value, (list, tuple)):
            return [self.data(v) for v in value]
        return value
