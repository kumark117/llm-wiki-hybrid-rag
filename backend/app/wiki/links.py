"""``[[slug]]`` and ``[[slug|label]]`` link parsing (WIKI-010, D16)."""
from __future__ import annotations

import re
from dataclasses import dataclass

_LINK = re.compile(r"\[\[([a-z0-9][a-z0-9-]*)(?:\|([^\]]*))?\]\]")
SLUG_RE = re.compile(r"^[a-z0-9]+(?:-[a-z0-9]+)*$")


@dataclass(frozen=True)
class ParsedLink:
    slug: str
    label: str


def parse_links(content: str) -> list[ParsedLink]:
    """Links in order of appearance, de-duplicated by slug."""
    seen: dict[str, ParsedLink] = {}
    for m in _LINK.finditer(content):
        seen.setdefault(m.group(1), ParsedLink(m.group(1), (m.group(2) or "").strip()))
    return list(seen.values())


def render_links(content: str, live_slugs: set[str]) -> str:
    """Turn live links into Markdown links and show unresolved or archived targets as plain text."""

    def sub(m: re.Match[str]) -> str:
        slug, label = m.group(1), (m.group(2) or m.group(1))
        return f"[{label}](/wiki/{slug})" if slug in live_slugs else label

    return _LINK.sub(sub, content)


def slugify(text: str) -> str:
    """Lower-case words joined by hyphens."""
    return re.sub(r"[^a-z0-9]+", "-", text.lower()).strip("-") or "page"
