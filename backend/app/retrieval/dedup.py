"""Cross-source deduplication (CE-06, RAG-014)."""
from __future__ import annotations

from app.domain.models import Candidate
from app.domain.text import normalize

OVERLAP = 0.8


def _words(c: Candidate) -> set[str]:
    return set(normalize(c.text).split())


def _overlap(a: set[str], b: set[str]) -> float:
    """Containment of the smaller set in the larger one (catches a section copied into a longer page)."""
    if not a or not b:
        return 0.0
    return len(a & b) / min(len(a), len(b))


def dedup(cands: list[Candidate]) -> tuple[list[Candidate], list[Candidate]]:
    """Merge duplicates. Returns (kept, dropped). Repository text wins over Wiki text, and the survivor keeps the Wiki provenance.

    CONTEXT-ENG: CE-06 (cross-source dedup by path + content overlap)
    Enters the window : the survivor of each duplicate group, with ``also_in_wiki`` provenance if a Wiki passage repeated it
    Kept out          : exact repeats (same chunk id), identical text in two files, and Wiki passages that restate a repository chunk
    Why               : the same text must not fill the budget twice
    Fails how         : a needed passage vanishes -> its decision reads dup_of:<id> in the manifest
    Evidence          : tests/test_m13_query.py::test_cross_source_duplicates_merge_and_keep_wiki_provenance
    Settings          : none (overlap threshold 0.8 is a constant)
    """
    kept: list[Candidate] = []
    dropped: list[Candidate] = []
    words: dict[str, set[str]] = {}
    for c in sorted(cands, key=lambda x: (x.source_type != "repository", cands.index(x))):  # repository first
        w = words.setdefault(c.chunk_id, _words(c))
        twin = next((k for k in kept if k.chunk_id == c.chunk_id or (k.source_type == c.source_type == "repository" and k.text == c.text)
                     or (k.source_type != c.source_type and _overlap(w, words[k.chunk_id]) >= OVERLAP and min(len(w), len(words[k.chunk_id])) >= 8)), None)
        if twin is None:
            words[c.chunk_id] = w
            kept.append(c)
            continue
        if c.chunk_id == twin.chunk_id:  # the same chunk reached us by two routes: merge, do not list twice
            twin.dense_rank = twin.dense_rank or c.dense_rank
            twin.keyword_rank = twin.keyword_rank or c.keyword_rank
            twin.techniques += [t for t in c.techniques if t not in twin.techniques]
            continue
        c.decision = f"dup_of:{twin.chunk_id}"
        if c.source_type == "wiki":
            twin.also_in_wiki.append(c.source_uri)
        twin.dense_rank = twin.dense_rank or c.dense_rank
        twin.keyword_rank = twin.keyword_rank or c.keyword_rank
        if "CE-06" not in twin.techniques:
            twin.techniques.append("CE-06")
        dropped.append(c)
    order = {c.chunk_id: i for i, c in enumerate(cands)}
    kept.sort(key=lambda x: order.get(x.chunk_id, 0))
    return kept, dropped
