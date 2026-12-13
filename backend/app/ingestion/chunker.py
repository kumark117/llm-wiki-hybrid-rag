"""Code-aware chunking with line ranges and situating headers (CE-01, CE-02)."""
from __future__ import annotations

import re
from dataclasses import dataclass

from app.domain.tokens import count_tokens

MAX_CHUNK_TOKENS = 500

_PY = re.compile(r"^(?:async\s+def|def|class)\s+(\w+)")
_PY_METHOD = re.compile(r"^    (?:async\s+def|def)\s+(\w+)")
_TS = re.compile(r"^(?:export\s+)?(?:default\s+)?(?:declare\s+)?(?:abstract\s+)?(?:async\s+)?"
                 r"(?:function\*?|class|interface|type|enum|const|let|var)\s+(\w+)")
_GENERIC = re.compile(r"^(?:public\s+|private\s+|protected\s+|static\s+|func\s+|fn\s+|pub\s+fn\s+|def\s+|class\s+)+(\w+)")
_HEADING = re.compile(r"^(#{1,6})\s+(.+?)\s*#*\s*$")


@dataclass
class RawChunk:
    """A chunk before ids and embeddings are attached."""

    title: str
    text: str
    line_start: int
    line_end: int


def make_header(repo: str, path: str, title: str) -> str:
    """Situating header placed in front of the text that is embedded.

    CONTEXT-ENG: CE-02 (situating header on every chunk)
    Enters the window : ``repo | path | symbol`` text in front of each chunk when it is embedded and keyword-indexed
    Kept out          : nothing; it is added, never removed
    Why               : a chunk that cannot be understood alone retrieves badly
    Fails how         : wrong titles -> check the chunk snapshot test
    Evidence          : tests/test_m11_ingestion.py::test_ingestion_activates_index_with_traceable_chunks
    Settings          : none
    """
    return f"repo: {repo} | path: {path} | {title}"


def _windows(lines: list[str], start: int, end: int, title: str) -> list[RawChunk]:
    """Split lines[start:end] into pieces of at most MAX_CHUNK_TOKENS, never cutting a line."""
    out: list[RawChunk] = []
    cur: list[str] = []
    cur_start = start
    tokens = 0
    for i in range(start, end):
        t = count_tokens(lines[i]) + 1
        if cur and tokens + t > MAX_CHUNK_TOKENS:
            out.append(RawChunk(title, "\n".join(cur), cur_start + 1, i))
            cur, cur_start, tokens = [], i, 0
        cur.append(lines[i])
        tokens += t
    if cur and "".join(cur).strip():
        out.append(RawChunk(title, "\n".join(cur), cur_start + 1, end))
    for c in out:  # drop trailing blank lines so ranges point at real code
        while c.text.endswith("\n") or c.text.endswith(" "):
            c.text = c.text.rstrip()
        c.line_end = max(c.line_start, c.line_start + c.text.count("\n"))
    if len(out) > 1:
        out = [RawChunk(f"{title} (part {n + 1})", c.text, c.line_start, c.line_end) for n, c in enumerate(out)]
    return out


def _segment(lines: list[str], bounds: list[tuple[int, str]], title0: str) -> list[RawChunk]:
    """Cut the file at boundary lines. Text before the first boundary is the module header."""
    out: list[RawChunk] = []
    if not bounds:
        return _windows(lines, 0, len(lines), title0)
    if "".join(lines[: bounds[0][0]]).strip():
        out += _windows(lines, 0, bounds[0][0], f"{title0} (header)")
    for n, (start, name) in enumerate(bounds):
        end = bounds[n + 1][0] if n + 1 < len(bounds) else len(lines)
        out += _windows(lines, start, end, name)
    return out


def _attach_decorators(lines: list[str], idx: int) -> int:
    """Move a boundary up over decorators/comments directly above it."""
    while idx > 0 and (lines[idx - 1].startswith("@") or lines[idx - 1].startswith("#") or lines[idx - 1].startswith("//")):
        idx -= 1
    return idx


def _python(lines: list[str]) -> list[RawChunk]:
    bounds = []
    for i, ln in enumerate(lines):
        if m := _PY.match(ln):
            bounds.append((_attach_decorators(lines, i), m.group(1)))
    chunks = _segment(lines, bounds, "module")
    out: list[RawChunk] = []
    for c in chunks:  # split big classes at their methods
        if count_tokens(c.text) > MAX_CHUNK_TOKENS and c.text.startswith(("class ", "@")):
            sub = c.text.split("\n")
            mb = [(i, f"{c.title}.{m.group(1)}") for i, ln in enumerate(sub) if (m := _PY_METHOD.match(ln))]
            if mb:
                for s in _segment(sub, mb, c.title):
                    out.append(RawChunk(s.title, s.text, s.line_start + c.line_start - 1, s.line_end + c.line_start - 1))
                continue
        out.append(c)
    return out


def _by_regex(lines: list[str], pat: re.Pattern[str]) -> list[RawChunk]:
    bounds = [(_attach_decorators(lines, i), m.group(1)) for i, ln in enumerate(lines) if (m := pat.match(ln))]
    return _segment(lines, bounds, "file")


def _markdown(lines: list[str], doc_title: str) -> list[RawChunk]:
    """Split at headings; titles are heading paths like ``Guide > Install > Linux``."""
    stack: list[tuple[int, str]] = []
    bounds: list[tuple[int, str]] = []
    fenced = False
    for i, ln in enumerate(lines):
        if ln.lstrip().startswith("```"):
            fenced = not fenced
        if fenced:
            continue
        if m := _HEADING.match(ln):
            level = len(m.group(1))
            while stack and stack[-1][0] >= level:
                stack.pop()
            stack.append((level, m.group(2)))
            bounds.append((i, " > ".join(t for _, t in stack)))
    out = _segment(lines, bounds, doc_title)
    return [c for c in out if any(ln.strip() and not _HEADING.match(ln) for ln in c.text.splitlines())]


def chunk_text(path: str, text: str, language: str) -> list[RawChunk]:
    """Split a file at function/class boundaries (code) or headings (Markdown), recording line ranges.

    CONTEXT-ENG: CE-01 (structure-aware chunking)
    Enters the window : whole chunks, never half a function or section
    Kept out          : blank-only chunks, secret-bearing chunks (handled by the secret scan)
    Why               : a chunk that cuts an idea in half cannot be understood or cited
    Fails how         : a very long function is split into "(part n)" pieces at line boundaries
    Evidence          : tests/test_m11_ingestion.py::test_chunk_snapshots
    Settings          : MAX_CHUNK_TOKENS
    """
    lines = text.splitlines()
    if not lines:
        return []
    title0 = path.rsplit("/", 1)[-1]
    if language == "python":
        return _python(lines)
    if language in ("typescript", "javascript"):
        return _by_regex(lines, _TS)
    if language == "markdown":
        return _markdown(lines, title0)
    if language in ("go", "java", "rust", "shell", "sql"):
        return _by_regex(lines, _GENERIC)
    return _windows(lines, 0, len(lines), title0)
