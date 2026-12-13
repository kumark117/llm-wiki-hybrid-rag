"""Versioned prompt files with a header (version, purpose, change reason, evaluation run) (§6.7)."""
from __future__ import annotations

import re
from dataclasses import dataclass
from pathlib import Path

PROMPTS = Path(__file__).parent / "prompts"


@dataclass(frozen=True)
class Prompt:
    name: str
    version: int
    purpose: str
    body: str
    raw: str


def load_prompt(name: str, directory: Path = PROMPTS) -> Prompt:
    """Read ``<name>.md`` and split its header from the body."""
    raw = (directory / f"{name}.md").read_text(encoding="utf-8")
    m = re.match(r"---\n(.*?)\n---\n(.*)", raw, re.S)
    if not m:
        raise ValueError(f"prompt {name} has no header")
    head = dict(line.split(": ", 1) for line in m.group(1).splitlines() if ": " in line)
    return Prompt(name, int(head["version"]), head.get("purpose", ""), m.group(2).strip(), raw)
