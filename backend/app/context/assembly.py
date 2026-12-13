"""Budgeted evidence selection, deliberate ordering, abstention and the context manifest."""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from app.config import RuntimeConfig
from app.domain.models import Candidate


@dataclass
class Assembly:
    included: list[Candidate] = field(default_factory=list)
    dropped: list[Candidate] = field(default_factory=list)  # over_budget / source_cap
    evidence_used: int = 0


def source_key(c: Candidate) -> str:
    """Per-source cap key: a repository file or a Wiki document."""
    return f"wiki:{c.wiki_slug}" if c.source_type == "wiki" else f"repo:{c.path}"


def assemble_evidence(ranked: list[Candidate], cfg: RuntimeConfig) -> Assembly:
    """Select the passages that enter the model's context.

    CONTEXT-ENG: CE-08 (token budget, per-source cap, whole chunks), CE-09 (best-first ordering)
    Enters the window : reranked passages, whole, best-first, while they fit the remaining budget
    Kept out          : a passage that does not fit (over_budget), and the 4th+ chunk of one file or page (source_cap)
    Why               : long context lowers recall of detail and costs more; one source must not crowd out the rest
    Fails how         : a needed passage is dropped -> read the decision per candidate in the manifest
    Evidence          : tests/test_m13_query.py::test_budget_properties
    Settings          : evidence_tokens, chunks_per_source
    """
    out = Assembly()
    per_source: dict[str, int] = {}
    for c in ranked:
        key = source_key(c)
        if per_source.get(key, 0) >= cfg.chunks_per_source:
            c.decision = "source_cap"
            out.dropped.append(c)
        elif out.evidence_used + c.tokens > cfg.evidence_tokens:
            c.decision = "over_budget"
            out.dropped.append(c)
        else:
            c.decision = "included"
            for t in ("CE-08", "CE-09"):
                if t not in c.techniques:
                    c.techniques.append(t)
            per_source[key] = per_source.get(key, 0) + 1
            out.evidence_used += c.tokens
            out.included.append(c)
    return out


def should_abstain(ranked: list[Candidate], cfg: RuntimeConfig, used_fallback: bool) -> bool:
    """Abstain when nothing was retrieved, or (only if a threshold is set and a real reranker scored) the best score is below it.

    CONTEXT-ENG: CE-12 (low-evidence abstention)
    Enters the window : nothing; the model is not called when this returns True
    Kept out          : the whole answer step; the nearest sources are still shown to the user
    Why               : a confident answer built from noise is worse than "not found"
    Fails how         : a good answer is refused -> check the threshold and whether the fallback reranker was active
    Evidence          : tests/test_m13_query.py::test_abstention_rules
    Settings          : abstention_threshold (off by default; ignored under the fallback reranker; applies to the best score only)
    """
    if not ranked:
        return True
    if cfg.abstention_threshold is None or used_fallback:
        return False
    return max(c.rerank_score or 0.0 for c in ranked) < cfg.abstention_threshold


def build_manifest(*, run_id: str, cfg: RuntimeConfig, prompt_version: str, assembly: Assembly, dropped_dups: list[Candidate],
                   all_ranked: list[Candidate], picked_slugs: list[str], history: dict[str, Any], abstained: bool, extra: dict[str, Any]) -> dict[str, Any]:
    """The per-run context manifest: IDs, scores, counts and one decision per candidate; no chunk text.

    CONTEXT-ENG: CE-13 (context manifest per run)
    Enters the window : nothing; it records what did
    Kept out          : chunk text, prompts and answers (safe under OBS-008)
    Why               : "why did it say that?" must be answerable from stored facts
    Fails how         : a candidate without a decision -> assemble_evidence missed it; the test checks one decision each
    Evidence          : tests/test_m13_query.py::test_manifest_has_one_decision_per_candidate
    Settings          : evidence_tokens
    """
    cands = []
    seen: set[str] = set()
    for c in [*all_ranked, *dropped_dups]:
        if c.chunk_id in seen:  # one decision per chunk id, even if it arrived by two routes
            continue
        seen.add(c.chunk_id)
        cands.append({"chunk_id": c.chunk_id, "source_type": c.source_type, "ref": c.source_uri, "via": c.via, "dense_rank": c.dense_rank,
                      "keyword_rank": c.keyword_rank, "rerank_score": c.rerank_score, "tokens": c.tokens, "decision": c.decision or "not_ranked",
                      "also_in_wiki": c.also_in_wiki, "techniques": c.techniques})
    return {"run_id": run_id, "config_fingerprint": cfg.fingerprint(), "prompt_version": prompt_version, "abstained": abstained,
            "budget": {"evidence_limit": cfg.evidence_tokens, "evidence_used": assembly.evidence_used},
            "history": history, "picked_slugs": picked_slugs, "candidates": cands, **extra}
