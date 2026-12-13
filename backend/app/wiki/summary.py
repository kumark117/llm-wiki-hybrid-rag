"""Deterministic one-line page summaries (used in the contents list, CE-19)."""
from __future__ import annotations

import re

from app.ingestion.secrets import redact_text


def extract_summary(content: str, limit: int = 160) -> str:
    """First sentence of the Summary section, else the first prose paragraph."""
    m = re.search(r"(?im)^#{1,3}\s*summary\s*\n+(.+?)(?:\n\s*\n|\n#|\Z)", content, re.S)
    text = m.group(1) if m else next((p for p in re.split(r"\n\s*\n", content) if p.strip() and not p.lstrip().startswith("#")), "")
    text = re.sub(r"\s+", " ", re.sub(r"\[\[([^\]|]+)(?:\|([^\]]*))?\]\]", lambda x: x.group(2) or x.group(1), text)).strip()
    first = re.split(r"(?<=[.!?])\s", text, maxsplit=1)[0]
    return redact_text(first[:limit])[0]  # the summary reaches the model, so secrets are masked
