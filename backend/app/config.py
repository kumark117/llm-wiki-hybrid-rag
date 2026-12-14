"""Configuration: environment secrets (``Settings``) and tunable defaults (``RuntimeConfig``)."""
from __future__ import annotations

import hashlib
import json

from pydantic import BaseModel, Field, SecretStr
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    """Environment settings. Secrets are ``SecretStr`` so they never print."""

    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    app_anthropic_api_key: SecretStr | None = Field(default=None, alias="APP_ANTHROPIC_API_KEY")
    voyage_api_key: SecretStr | None = Field(default=None, alias="VOYAGE_API_KEY")
    pinecone_api_key: SecretStr | None = Field(default=None, alias="PINECONE_API_KEY")
    pinecone_index: str = Field(default="llm-wiki-hyb-rag", alias="PINECONE_INDEX")
    database_url: str = Field(default="sqlite+aiosqlite:///./app.db", alias="DATABASE_URL")
    redis_url: str = Field(default="redis://127.0.0.1:6379/0", alias="REDIS_URL")
    session_secret: SecretStr = Field(default=SecretStr("dev-only-change-me"), alias="SESSION_SECRET")
    repository_root: str = Field(default="", alias="REPOSITORY_ROOT")
    golden_dir: str = Field(default="golden", alias="GOLDEN_DIR")
    admin_password: SecretStr | None = Field(default=None, alias="APP_ADMIN_PASSWORD")
    user_password: SecretStr | None = Field(default=None, alias="APP_USER_PASSWORD")
    use_real_providers: bool = Field(default=False, alias="APP_USE_REAL_PROVIDERS")
    host: str = "127.0.0.1"

    def secret_values(self) -> list[str]:
        """All configured secret values, for the redactor."""
        vals = [self.app_anthropic_api_key, self.voyage_api_key, self.pinecone_api_key,
                self.session_secret, self.admin_password, self.user_password]
        return [v.get_secret_value() for v in vals if v is not None and v.get_secret_value()]


class RuntimeConfig(BaseModel):
    """Tunable defaults of §1.10. All are settings, not constants (CFG-004)."""

    answer_model: str = "claude-sonnet-5-5"
    judge_model: str = "claude-opus-5-5"
    utility_model: str = "claude-haiku-5-5"
    embedding_model: str = "voyage-code-4"
    embedding_dimension: int = 1024
    reranker: str = "rerank-3"
    effort: str = "low"
    retrieval_mode: str = "hybrid"  # vector_only | hybrid
    lexical: bool = True
    evidence_tokens: int = 8000
    # Judged metrics for the Wiki comparison. The verdict needs faithfulness and context_recall; the others only add cost (5 judge calls per answer).
    eval_metrics: list[str] = ["faithfulness", "answer_relevancy", "context_precision", "context_recall", "answer_correctness"]
    system_tokens: int = 800
    question_tokens: int = 600
    history_tokens: int = 1500
    answer_max_tokens: int = 4000
    chunks_per_source: int = 3
    repo_dense_k: int = 20
    repo_keyword_k: int = 20
    repo_pool: int = 30
    wiki_dense_k: int = 10
    wiki_keyword_k: int = 10
    wiki_pool: int = 15
    rrf_k: int = 60
    index_selection: bool = True
    index_picks: int = 3
    index_chunks_per_page: int = 2
    index_list_tokens: int = 2000
    link_expansion: bool = True
    link_start_pages: int = 3
    link_chunks: int = 5
    citation_follow: bool = True
    citation_chunks: int = 5
    wiki_max_pages: int = 25
    wiki_source_tokens: int = 30000
    model_lint_interval_days: int = 7
    model_lint_max_usd: float = 1.0
    spend_cap_usd: float = 3.0  # hard cap on ALL paid provider calls, enforced by the spend guard (owner decision 2026-12-14)
    rule_lint: bool = True
    model_lint: bool = True
    auto_refresh_drafts: bool = False
    commentary_prompt_version: int = 1
    abstention_threshold: float | None = None
    answer_style: str = ""
    model_retries: int = 2
    model_timeout_seconds: float = 120.0
    retry_backoff_seconds: float = 0.5
    cache_enabled: bool = False
    cache_ttl_seconds: int = 3600
    heartbeat_timeout_seconds: float = 90.0
    max_files: int = 5000
    max_file_bytes: int = 1_000_000
    log_retention_days: int = 7
    span_retention_days: int = 30
    namespace_retention_days: int = 7
    agent_timeout_seconds: float = 20.0
    prompt_versions: dict[str, str] = Field(default_factory=dict)

    def fingerprint(self) -> str:
        """Stable hash of everything that can change a result (CFG-006)."""
        blob = json.dumps(self.model_dump(), sort_keys=True, default=str)
        return hashlib.sha256(blob.encode()).hexdigest()[:16]
