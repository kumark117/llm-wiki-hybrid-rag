"""Domain value objects. No framework imports; separate from ORM rows and API schemas."""
from __future__ import annotations

from typing import Any, Literal

from pydantic import BaseModel, Field

SourceType = Literal["repository", "wiki"]
Via = Literal["search", "link", "index", "citation"]


class ChunkData(BaseModel):
    """One indexable piece of text with its provenance."""

    chunk_id: str
    corpus: Literal["repo", "wiki"]
    path: str  # repo path, or wiki slug
    title: str  # symbol or heading path
    header: str  # situating header (CE-02)
    text: str
    line_start: int = 0
    line_end: int = 0
    content_hash: str
    language: str = ""
    version_id: str | None = None  # wiki version id
    tokens: int = 0


class Candidate(BaseModel):
    """A retrieved passage on its way to the context window."""

    chunk_id: str
    source_type: SourceType
    path: str
    title: str
    text: str
    tokens: int
    line_start: int = 0
    line_end: int = 0
    version_id: str | None = None
    wiki_slug: str | None = None
    dense_rank: int | None = None
    keyword_rank: int | None = None
    rerank_score: float | None = None
    via: Via = "search"
    also_in_wiki: list[str] = Field(default_factory=list)  # provenance kept on merged items (RAG-014)
    wiki_citations: list[str] = Field(default_factory=list)  # path#Lstart-Lend cited by a wiki chunk
    decision: str = ""
    techniques: list[str] = Field(default_factory=list)

    @property
    def source_uri(self) -> str:
        """Citation URI shown to the model and the user."""
        if self.source_type == "wiki":
            return f"wiki://{self.wiki_slug or self.path}@{self.version_id or '?'}"
        return f"repo://{self.path}#L{self.line_start}-{self.line_end}"


class AgentResult(BaseModel):
    """What one retrieval agent returns, including its own status (agent error rule, §7.3)."""

    agent: Literal["repository", "wiki"]
    status: Literal["ok", "failed", "timeout"] = "ok"
    hits: list[Candidate] = Field(default_factory=list)
    warnings: list[str] = Field(default_factory=list)
    picked_slugs: list[str] = Field(default_factory=list)
    duration_ms: int = 0


class Usage(BaseModel):
    input_tokens: int = 0
    output_tokens: int = 0
    thinking_tokens: int = 0
    cache_read_tokens: int = 0
    cache_write_tokens: int = 0

    @property
    def total(self) -> int:
        return self.input_tokens + self.output_tokens + self.thinking_tokens


class SearchResultBlock(BaseModel):
    """Evidence passed to the model as a ``search_result`` block with citations enabled (CE-10)."""

    index: int
    source: str
    title: str
    content: list[str]  # small blocks, so citations can be fine grained
    chunk_id: str


class ChatRequest(BaseModel):
    """A provider-neutral model request. ``meta`` is read only by fake adapters."""

    purpose: str  # answer | rewrite | pick_pages | plan | write_page | lint | summarize | judge
    model: str
    system: str
    history: list[dict[str, str]] = Field(default_factory=list)
    evidence: list[SearchResultBlock] = Field(default_factory=list)
    question: str = ""
    max_tokens: int = 4000
    effort: str = "low"
    meta: dict[str, Any] = Field(default_factory=dict)


class Citation(BaseModel):
    block_index: int
    cited_text: str = ""


class ChatResponse(BaseModel):
    text: str
    citations: list[Citation] = Field(default_factory=list)
    usage: Usage = Field(default_factory=Usage)
    model: str = ""
    stop_reason: str = "end_turn"
