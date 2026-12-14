"""ORM tables (Appendix A §12). Separate from domain objects and API schemas."""
from __future__ import annotations

import datetime as dt
from typing import Any

from sqlalchemy import JSON, Boolean, DateTime, Float, ForeignKey, Index, Integer, String, Text, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base, pk, ts


class User(Base):
    __tablename__ = "users"
    id: Mapped[str] = pk()
    username: Mapped[str] = mapped_column(String(64), unique=True)
    password_hash: Mapped[str] = mapped_column(String(255))
    role: Mapped[str] = mapped_column(String(16))  # admin | user
    created_at: Mapped[dt.datetime] = ts()


class SessionRow(Base):
    __tablename__ = "sessions"
    id: Mapped[str] = pk()  # opaque token hash
    user_id: Mapped[str] = mapped_column(ForeignKey("users.id"))
    csrf_token: Mapped[str] = mapped_column(String(64))
    expires_at: Mapped[dt.datetime] = mapped_column(DateTime(timezone=True))
    created_at: Mapped[dt.datetime] = ts()


class ConfigurationVersion(Base):
    __tablename__ = "configuration_versions"
    id: Mapped[str] = pk()
    fingerprint: Mapped[str] = mapped_column(String(32))
    config: Mapped[dict[str, Any]] = mapped_column(JSON)
    change_reason: Mapped[str] = mapped_column(Text, default="")
    active: Mapped[bool] = mapped_column(Boolean, default=True)
    created_at: Mapped[dt.datetime] = ts()


class Repository(Base):
    __tablename__ = "repositories"
    id: Mapped[str] = pk()
    name: Mapped[str] = mapped_column(String(128))
    root_path: Mapped[str] = mapped_column(Text)
    profile: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)
    active_index_version_id: Mapped[str | None] = mapped_column(String(32), nullable=True)
    created_at: Mapped[dt.datetime] = ts()


class IndexVersion(Base):
    __tablename__ = "index_versions"
    id: Mapped[str] = pk()
    repository_id: Mapped[str] = mapped_column(ForeignKey("repositories.id"))
    number: Mapped[int] = mapped_column(Integer)
    namespace: Mapped[str] = mapped_column(String(128), unique=True)
    status: Mapped[str] = mapped_column(String(24))  # building|verified|active|retired|failed
    embedding_model: Mapped[str] = mapped_column(String(64), default="")
    counts: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)
    created_at: Mapped[dt.datetime] = ts()
    activated_at: Mapped[dt.datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    __table_args__ = (
        UniqueConstraint("repository_id", "number"),
        Index("uq_one_active_index", "repository_id", unique=True,
              sqlite_where=(status == "active"), postgresql_where=(status == "active")),
    )


class SourceFile(Base):
    __tablename__ = "source_files"
    id: Mapped[str] = pk()
    index_version_id: Mapped[str] = mapped_column(ForeignKey("index_versions.id"), index=True)
    path: Mapped[str] = mapped_column(Text)
    content_hash: Mapped[str] = mapped_column(String(64))
    language: Mapped[str] = mapped_column(String(32), default="")
    status: Mapped[str] = mapped_column(String(16), default="ok")  # ok|skipped|failed
    reason: Mapped[str] = mapped_column(Text, default="")


class ChunkRow(Base):
    __tablename__ = "chunks"
    id: Mapped[str] = mapped_column(String(64), primary_key=True)  # deterministic chunk id
    corpus: Mapped[str] = mapped_column(String(8))  # repo | wiki
    namespace: Mapped[str] = mapped_column(String(128), index=True)
    index_version_id: Mapped[str | None] = mapped_column(String(32), nullable=True, index=True)
    wiki_version_id: Mapped[str | None] = mapped_column(String(32), nullable=True, index=True)
    path: Mapped[str] = mapped_column(Text)
    title: Mapped[str] = mapped_column(Text, default="")
    header: Mapped[str] = mapped_column(Text, default="")
    text: Mapped[str] = mapped_column(Text)
    line_start: Mapped[int] = mapped_column(Integer, default=0)
    line_end: Mapped[int] = mapped_column(Integer, default=0)
    content_hash: Mapped[str] = mapped_column(String(64))
    language: Mapped[str] = mapped_column(String(32), default="")
    tokens: Mapped[int] = mapped_column(Integer, default=0)


class EmbeddingCache(Base):
    __tablename__ = "embedding_cache"
    content_hash: Mapped[str] = mapped_column(String(64), primary_key=True)
    model: Mapped[str] = mapped_column(String(64), primary_key=True)
    dimension: Mapped[int] = mapped_column(Integer, primary_key=True)
    vector: Mapped[list[float]] = mapped_column(JSON)


class WikiSpace(Base):
    __tablename__ = "wiki_spaces"
    id: Mapped[str] = pk()
    name: Mapped[str] = mapped_column(String(128))
    seed_paths: Mapped[list[str]] = mapped_column(JSON, default=list)
    wiki_revision: Mapped[int] = mapped_column(Integer, default=0)
    last_rule_lint_at: Mapped[dt.datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    last_model_lint_at: Mapped[dt.datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    last_lint_revision: Mapped[str] = mapped_column(String(64), default="")
    created_at: Mapped[dt.datetime] = ts()


class WikiDocument(Base):
    __tablename__ = "wiki_documents"
    id: Mapped[str] = pk()
    wiki_id: Mapped[str] = mapped_column(ForeignKey("wiki_spaces.id"))
    slug: Mapped[str] = mapped_column(String(128))
    title: Mapped[str] = mapped_column(Text)
    doc_type: Mapped[str] = mapped_column(String(24), default="concept")
    origin: Mapped[str] = mapped_column(String(16), default="hand")  # seeded|generated|hand
    summary: Mapped[str] = mapped_column(Text, default="")
    status: Mapped[str] = mapped_column(String(16), default="active")  # active|archived
    indexed_version_id: Mapped[str | None] = mapped_column(String(32), nullable=True)
    stale: Mapped[bool] = mapped_column(Boolean, default=False)
    created_at: Mapped[dt.datetime] = ts()
    __table_args__ = (UniqueConstraint("wiki_id", "slug"),)


class WikiDocumentVersion(Base):
    __tablename__ = "wiki_document_versions"
    id: Mapped[str] = pk()
    document_id: Mapped[str] = mapped_column(ForeignKey("wiki_documents.id"), index=True)
    number: Mapped[int] = mapped_column(Integer)
    title: Mapped[str] = mapped_column(Text)
    content: Mapped[str] = mapped_column(Text)
    content_hash: Mapped[str] = mapped_column(String(64))
    state: Mapped[str] = mapped_column(String(16), default="draft")  # draft|published|rejected
    author: Mapped[str] = mapped_column(String(64), default="")
    provenance: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)
    build_id: Mapped[str | None] = mapped_column(String(32), nullable=True)
    verification: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)
    rulebook_version: Mapped[str] = mapped_column(String(16), default="")
    created_at: Mapped[dt.datetime] = ts()
    __table_args__ = (UniqueConstraint("document_id", "number"),)


class WikiIndexRecord(Base):
    __tablename__ = "wiki_index_records"
    id: Mapped[str] = pk()
    version_id: Mapped[str] = mapped_column(String(32), index=True)
    job_id: Mapped[str | None] = mapped_column(String(32), nullable=True)
    status: Mapped[str] = mapped_column(String(16))
    chunk_count: Mapped[int] = mapped_column(Integer, default=0)
    embedding_model: Mapped[str] = mapped_column(String(64), default="")
    namespace: Mapped[str] = mapped_column(String(128), default="")
    error: Mapped[str] = mapped_column(Text, default="")
    indexed_at: Mapped[dt.datetime] = ts()


class WikiSnapshot(Base):
    __tablename__ = "wiki_snapshots"
    id: Mapped[str] = pk()
    wiki_id: Mapped[str] = mapped_column(String(32))
    entries: Mapped[list[dict[str, Any]]] = mapped_column(JSON)  # [{document_id, slug, version_id}]
    created_at: Mapped[dt.datetime] = ts()


class WikiLink(Base):
    __tablename__ = "wiki_links"
    id: Mapped[str] = pk()
    from_version_id: Mapped[str] = mapped_column(String(32), index=True)
    from_document_id: Mapped[str] = mapped_column(String(32), index=True)
    to_document_id: Mapped[str | None] = mapped_column(String(32), nullable=True, index=True)
    to_slug: Mapped[str] = mapped_column(String(128))
    label: Mapped[str] = mapped_column(Text, default="")


class PageSource(Base):
    __tablename__ = "page_sources"
    id: Mapped[str] = pk()
    version_id: Mapped[str] = mapped_column(String(32), index=True)
    path: Mapped[str] = mapped_column(Text)
    content_hash: Mapped[str] = mapped_column(String(64))


class WikiBuildRun(Base):
    __tablename__ = "wiki_build_runs"
    id: Mapped[str] = pk()
    wiki_id: Mapped[str] = mapped_column(String(32))
    status: Mapped[str] = mapped_column(String(24))  # planned|plan_approved|writing|review|done|failed
    plan: Mapped[list[dict[str, Any]]] = mapped_column(JSON, default=list)
    estimate: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)
    results: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)
    rulebook_version: Mapped[str] = mapped_column(String(16), default="")
    kind: Mapped[str] = mapped_column(String(16), default="build")  # build|refresh|proposal
    created_at: Mapped[dt.datetime] = ts()


class WikiLintFinding(Base):
    __tablename__ = "wiki_lint_findings"
    id: Mapped[str] = pk()
    run_id: Mapped[str] = mapped_column(String(32), index=True)
    kind: Mapped[str] = mapped_column(String(32))
    document_id: Mapped[str | None] = mapped_column(String(32), nullable=True)
    check_basis: Mapped[str] = mapped_column(String(24))  # rule_check|checked_against_source|not_checked
    message: Mapped[str] = mapped_column(Text)
    created_at: Mapped[dt.datetime] = ts()


class WikiAudit(Base):
    __tablename__ = "wiki_audit"
    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    ts: Mapped[dt.datetime] = ts()
    wiki_id: Mapped[str | None] = mapped_column(String(32), nullable=True)
    document_id: Mapped[str | None] = mapped_column(String(32), nullable=True)
    version_id: Mapped[str | None] = mapped_column(String(32), nullable=True)
    operation: Mapped[str] = mapped_column(String(32), index=True)
    actor: Mapped[str] = mapped_column(String(64), default="")
    process: Mapped[str] = mapped_column(String(8), default="api")
    status: Mapped[str] = mapped_column(String(10), default="ok")
    message: Mapped[str] = mapped_column(Text)
    request_id: Mapped[str | None] = mapped_column(String(32), nullable=True)
    job_id: Mapped[str | None] = mapped_column(String(32), nullable=True, index=True)
    run_id: Mapped[str | None] = mapped_column(String(32), nullable=True, index=True)
    build_id: Mapped[str | None] = mapped_column(String(32), nullable=True)
    duration_ms: Mapped[int | None] = mapped_column(Integer, nullable=True)
    model: Mapped[str | None] = mapped_column(String(64), nullable=True)
    input_tokens: Mapped[int | None] = mapped_column(Integer, nullable=True)
    output_tokens: Mapped[int | None] = mapped_column(Integer, nullable=True)
    details: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)


class BackgroundJob(Base):
    __tablename__ = "background_jobs"
    id: Mapped[str] = pk()
    kind: Mapped[str] = mapped_column(String(32))
    queue: Mapped[str] = mapped_column(String(16))
    status: Mapped[str] = mapped_column(String(24), index=True)  # queued|running|succeeded|partially_succeeded|failed|cancelled
    payload: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)
    result: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)
    error: Mapped[str] = mapped_column(Text, default="")
    idempotency_key: Mapped[str | None] = mapped_column(String(128), nullable=True, unique=True)
    attempts: Mapped[int] = mapped_column(Integer, default=0)
    max_attempts: Mapped[int] = mapped_column(Integer, default=3)
    progress: Mapped[float] = mapped_column(Float, default=0.0)
    heartbeat_at: Mapped[dt.datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    cancel_requested: Mapped[bool] = mapped_column(Boolean, default=False)
    trace_context: Mapped[str] = mapped_column(String(64), default="")
    created_by: Mapped[str] = mapped_column(String(32), default="")
    created_at: Mapped[dt.datetime] = ts()
    finished_at: Mapped[dt.datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class IngestionJobEvent(Base):
    __tablename__ = "ingestion_job_events"
    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    job_id: Mapped[str] = mapped_column(String(32), index=True)
    ts: Mapped[dt.datetime] = ts()
    stage: Mapped[str] = mapped_column(String(32))
    message: Mapped[str] = mapped_column(Text)
    details: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)


class Conversation(Base):
    __tablename__ = "conversations"
    id: Mapped[str] = pk()
    user_id: Mapped[str] = mapped_column(String(32), index=True)
    title: Mapped[str] = mapped_column(Text, default="")
    summary: Mapped[str] = mapped_column(Text, default="")
    summary_through_run_id: Mapped[str | None] = mapped_column(String(32), nullable=True)
    created_at: Mapped[dt.datetime] = ts()
    updated_at: Mapped[dt.datetime] = ts()


class QueryRun(Base):
    __tablename__ = "query_runs"
    id: Mapped[str] = pk()
    user_id: Mapped[str] = mapped_column(String(32), index=True)
    conversation_id: Mapped[str | None] = mapped_column(String(32), nullable=True, index=True)
    question: Mapped[str] = mapped_column(Text)
    standalone_question: Mapped[str] = mapped_column(Text, default="")
    answer: Mapped[str] = mapped_column(Text, default="")
    status: Mapped[str] = mapped_column(String(16), default="running")  # running|ok|partial|abstained|failed
    retrieval_mode: Mapped[str] = mapped_column(String(16), default="hybrid")
    config_fingerprint: Mapped[str] = mapped_column(String(32), default="")
    index_version_id: Mapped[str | None] = mapped_column(String(32), nullable=True)
    wiki_revision: Mapped[int] = mapped_column(Integer, default=0)
    model: Mapped[str] = mapped_column(String(64), default="")
    cache_status: Mapped[str] = mapped_column(String(16), default="bypass")  # hit|miss|bypass|expired|invalidated
    warnings: Mapped[list[str]] = mapped_column(JSON, default=list)
    timings: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)
    usage: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)
    trace_id: Mapped[str] = mapped_column(String(32), default="")
    request_id: Mapped[str] = mapped_column(String(32), default="")
    created_at: Mapped[dt.datetime] = ts()


class QuerySource(Base):
    __tablename__ = "query_sources"
    id: Mapped[str] = pk()
    run_id: Mapped[str] = mapped_column(String(32), index=True)
    chunk_id: Mapped[str] = mapped_column(String(64))
    source_type: Mapped[str] = mapped_column(String(12))
    ref: Mapped[str] = mapped_column(Text)
    cited: Mapped[bool] = mapped_column(Boolean, default=False)
    position: Mapped[int] = mapped_column(Integer, default=0)
    text: Mapped[str] = mapped_column(Text, default="")  # kept so evaluation is reproducible (§9.3)


class ContextManifestRow(Base):
    __tablename__ = "context_manifests"
    run_id: Mapped[str] = mapped_column(String(32), primary_key=True)
    manifest: Mapped[dict[str, Any]] = mapped_column(JSON)


class QueryFeedback(Base):
    __tablename__ = "query_feedback"
    id: Mapped[str] = pk()
    run_id: Mapped[str] = mapped_column(String(32), index=True)
    user_id: Mapped[str] = mapped_column(String(32))
    helpful: Mapped[bool] = mapped_column(Boolean)
    reason: Mapped[str] = mapped_column(Text, default="")


class CacheEntry(Base):
    __tablename__ = "cache_entries"
    full_key: Mapped[str] = mapped_column(String(64), primary_key=True)
    lookup_key: Mapped[str] = mapped_column(String(64), index=True)
    created_at: Mapped[dt.datetime] = ts()
    expires_at: Mapped[dt.datetime] = mapped_column(DateTime(timezone=True))


class GoldenDataset(Base):
    __tablename__ = "golden_datasets"
    id: Mapped[str] = pk()
    name: Mapped[str] = mapped_column(String(128), unique=True)
    created_at: Mapped[dt.datetime] = ts()


class GoldenDatasetVersion(Base):
    __tablename__ = "golden_dataset_versions"
    id: Mapped[str] = pk()
    dataset_id: Mapped[str] = mapped_column(ForeignKey("golden_datasets.id"))
    number: Mapped[int] = mapped_column(Integer)
    frozen: Mapped[bool] = mapped_column(Boolean, default=False)
    used: Mapped[bool] = mapped_column(Boolean, default=False)
    created_at: Mapped[dt.datetime] = ts()
    __table_args__ = (UniqueConstraint("dataset_id", "number"),)


class GoldenDatasetItem(Base):
    __tablename__ = "golden_dataset_items"
    id: Mapped[str] = pk()
    version_id: Mapped[str] = mapped_column(String(32), index=True)
    record_id: Mapped[str] = mapped_column(String(64))
    question: Mapped[str] = mapped_column(Text)
    reference_answer: Mapped[str] = mapped_column(Text, default="")
    reference_sources: Mapped[list[str]] = mapped_column(JSON, default=list)
    category: Mapped[str] = mapped_column(String(32), default="")
    tags: Mapped[list[str]] = mapped_column(JSON, default=list)
    author: Mapped[str] = mapped_column(String(64), default="")
    written_on: Mapped[str] = mapped_column(String(16), default="")
    notes: Mapped[str] = mapped_column(Text, default="")
    active: Mapped[bool] = mapped_column(Boolean, default=True)
    __table_args__ = (UniqueConstraint("version_id", "record_id"),)


class EvaluationRun(Base):
    __tablename__ = "evaluation_runs"
    id: Mapped[str] = pk()
    kind: Mapped[str] = mapped_column(String(16))  # comparison|golden|user
    dataset_version_id: Mapped[str | None] = mapped_column(String(32), nullable=True)
    mode: Mapped[str] = mapped_column(String(16), default="")
    pair_id: Mapped[str | None] = mapped_column(String(32), nullable=True)
    config: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)
    snapshot_id: Mapped[str | None] = mapped_column(String(32), nullable=True)
    index_version_id: Mapped[str | None] = mapped_column(String(32), nullable=True)
    status: Mapped[str] = mapped_column(String(16), default="running")
    aggregate: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)
    cost_usd: Mapped[float] = mapped_column(Float, default=0.0)
    is_baseline: Mapped[bool] = mapped_column(Boolean, default=False)
    created_at: Mapped[dt.datetime] = ts()


class EvaluationResult(Base):
    __tablename__ = "evaluation_results"
    id: Mapped[str] = pk()
    eval_key: Mapped[str] = mapped_column(String(64), unique=True)
    run_id: Mapped[str | None] = mapped_column(String(32), nullable=True)
    query_run_id: Mapped[str | None] = mapped_column(String(32), nullable=True, index=True)
    user_id: Mapped[str | None] = mapped_column(String(32), nullable=True)
    status: Mapped[str] = mapped_column(String(16), default="done")
    metrics: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)
    commentary: Mapped[str] = mapped_column(Text, default="")
    provenance: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)
    created_at: Mapped[dt.datetime] = ts()


class EvaluationItemResult(Base):
    __tablename__ = "evaluation_item_results"
    id: Mapped[str] = pk()
    run_id: Mapped[str] = mapped_column(String(32), index=True)
    record_id: Mapped[str] = mapped_column(String(64))
    query_run_id: Mapped[str | None] = mapped_column(String(32), nullable=True)
    answer: Mapped[str] = mapped_column(Text, default="")
    abstained: Mapped[bool] = mapped_column(Boolean, default=False)
    degraded: Mapped[bool] = mapped_column(Boolean, default=False)
    metrics: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)
    retrieval: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)
    corpus_labels: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)


class LogEvent(Base):
    __tablename__ = "log_events"
    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    ts: Mapped[dt.datetime] = ts()
    severity: Mapped[str] = mapped_column(String(8))
    component: Mapped[str] = mapped_column(String(64))
    message: Mapped[str] = mapped_column(Text)
    request_id: Mapped[str | None] = mapped_column(String(32), nullable=True, index=True)
    run_id: Mapped[str | None] = mapped_column(String(32), nullable=True, index=True)
    job_id: Mapped[str | None] = mapped_column(String(32), nullable=True, index=True)
    trace_id: Mapped[str | None] = mapped_column(String(32), nullable=True, index=True)
    data: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)


class SpanRow(Base):
    __tablename__ = "spans"
    id: Mapped[str] = mapped_column(String(16), primary_key=True)
    trace_id: Mapped[str] = mapped_column(String(32), index=True)
    parent_id: Mapped[str | None] = mapped_column(String(16), nullable=True)
    name: Mapped[str] = mapped_column(String(64))
    component: Mapped[str] = mapped_column(String(32), default="")
    status: Mapped[str] = mapped_column(String(10), default="ok")
    started_at: Mapped[dt.datetime] = mapped_column(DateTime(timezone=True))
    duration_ms: Mapped[float] = mapped_column(Float, default=0.0)
    request_id: Mapped[str | None] = mapped_column(String(32), nullable=True)
    run_id: Mapped[str | None] = mapped_column(String(32), nullable=True, index=True)
    job_id: Mapped[str | None] = mapped_column(String(32), nullable=True, index=True)
    attributes: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)


class AuditEvent(Base):
    __tablename__ = "audit_events"
    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    ts: Mapped[dt.datetime] = ts()
    actor: Mapped[str] = mapped_column(String(64))
    action: Mapped[str] = mapped_column(String(48))
    target: Mapped[str] = mapped_column(Text, default="")
    details: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)
    request_id: Mapped[str | None] = mapped_column(String(32), nullable=True)


class SpendLedger(Base):
    """One row per paid provider call: the running total is what the spend cap is checked against."""

    __tablename__ = "spend_ledger"
    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    ts: Mapped[dt.datetime] = ts()
    provider: Mapped[str] = mapped_column(String(16))  # anthropic | voyage
    model: Mapped[str] = mapped_column(String(64), default="")
    purpose: Mapped[str] = mapped_column(String(32), default="")
    usd: Mapped[float] = mapped_column(Float, default=0.0)
    estimated: Mapped[bool] = mapped_column(Boolean, default=False)  # True when the price is an assumption (embeddings, rerank)
    input_tokens: Mapped[int] = mapped_column(Integer, default=0)
    output_tokens: Mapped[int] = mapped_column(Integer, default=0)
    run_id: Mapped[str | None] = mapped_column(String(32), nullable=True)
    job_id: Mapped[str | None] = mapped_column(String(32), nullable=True)
