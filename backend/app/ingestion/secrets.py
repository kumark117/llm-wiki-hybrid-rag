"""Secret scanning (SEC-002). Findings carry a rule name and line number, never the value."""
from __future__ import annotations

import re
from dataclasses import dataclass

REDACTED = "[REDACTED-SECRET]"

RULES: list[tuple[str, re.Pattern[str]]] = [
    ("aws_access_key", re.compile(r"\b(?:AKIA|ASIA)[0-9A-Z]{16}\b")),
    ("private_key", re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY-----")),
    ("github_token", re.compile(r"\bgh[pousr]_[A-Za-z0-9]{30,}\b")),
    ("slack_token", re.compile(r"\bxox[baprs]-[A-Za-z0-9-]{10,}\b")),
    ("api_key_prefix", re.compile(r"\b(?:sk|pa|pcsk)[-_][A-Za-z0-9_\-]{16,}\b")),
    ("jwt", re.compile(r"\beyJ[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{10,}\b")),
    ("assigned_secret", re.compile(r"""(?i)\b(?:api[_-]?key|secret|token|passwd|password|auth)[\w-]*\s*[:=]\s*['"]([^'"\s]{8,})['"]""")),
]


@dataclass(frozen=True)
class SecretFinding:
    rule: str
    line: int  # 1-based, relative to the scanned text


def scan_text(text: str) -> list[SecretFinding]:
    """Find likely secrets. Reports where, never what."""
    out: list[SecretFinding] = []
    for i, line in enumerate(text.splitlines(), 1):
        for name, pat in RULES:
            if pat.search(line):
                out.append(SecretFinding(name, i))
    return out


def redact_text(text: str) -> tuple[str, list[SecretFinding], bool]:
    """Mask secrets. Returns (clean text, findings, skip) where skip means drop the whole chunk (private key blocks)."""
    findings = scan_text(text)
    if any(f.rule == "private_key" for f in findings):
        return "", findings, True
    if not findings:
        return text, [], False
    for name, pat in RULES:
        if name == "assigned_secret":
            text = pat.sub(lambda m: m.group(0).replace(m.group(1), REDACTED), text)
        else:
            text = pat.sub(REDACTED, text)
    return text, findings, False
