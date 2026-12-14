"""Wire adapters into a ``Deps`` container. The only place (with api/) that imports adapters."""
from __future__ import annotations

from app.adapters.fakes import (
    FakeChatModel,
    FakeEmbedding,
    FakeEvaluator,
    FakeJudge,
    FakeReranker,
    InMemoryCache,
    InMemoryLexicalStore,
    InMemoryVectorStore,
    LexicalReranker,
)
from app.adapters.inline_queue import InlineJobQueue
from app.config import RuntimeConfig, Settings
from app.container import Deps
from app.db.base import make_engine, make_sessionmaker
from app.observability.logging import LogBuffer
from app.observability.redact import Redactor
from app.observability.tracing import Tracer


def build_deps(settings: Settings | None = None, config: RuntimeConfig | None = None, *, fakes: bool = True) -> Deps:
    """Build the container. With ``fakes=True`` nothing leaves the machine.

    With real providers (``APP_USE_REAL_PROVIDERS=1``) the adapters in ``app.adapters.real`` are used.
    Those are UNVERIFIED: see docs/UNVERIFIED.md.
    """
    settings = settings or Settings()
    config = config or RuntimeConfig()
    redactor = Redactor(settings.secret_values())
    engine = make_engine(settings.database_url)
    common = dict(settings=settings, config=config, engine=engine, sessions=make_sessionmaker(engine),
                  redactor=redactor, tracer=Tracer(redactor), log_buffer=LogBuffer())
    if fakes and not settings.use_real_providers:
        embed = FakeEmbedding(dimension=128)
        return Deps(chat=FakeChatModel(), judge=FakeJudge(), embedder=embed, reranker=FakeReranker(),
                    fallback_reranker=LexicalReranker(), vector=InMemoryVectorStore(), lexical=InMemoryLexicalStore(),
                    cache=InMemoryCache(), queue=InlineJobQueue(), evaluator=FakeEvaluator(), **common)  # type: ignore[arg-type]
    from app.adapters import real  # noqa: PLC0415 - imported lazily; needs optional packages

    return real.build_real_deps(settings, config, common)


async def load_saved_config(deps: Deps) -> bool:
    """Apply the active saved configuration version at start-up, so a setting changed in the app (such as the spend cap)
    survives a restart. Returns True if one was applied. Unreadable or invalid saved values are ignored (defaults stay)."""
    from pydantic import ValidationError  # noqa: PLC0415
    from sqlalchemy import select  # noqa: PLC0415

    from app.db.models import ConfigurationVersion  # noqa: PLC0415

    async with deps.sessions() as s:
        row = (await s.execute(select(ConfigurationVersion).where(ConfigurationVersion.active.is_(True))
                               .order_by(ConfigurationVersion.created_at.desc()))).scalars().first()
    if row is None:
        return False
    try:
        deps.config = RuntimeConfig(**row.config)
    except (ValidationError, TypeError):
        return False
    return True
