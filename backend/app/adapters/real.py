"""Real provider adapters. UNVERIFIED: never run against live services in this build (see docs/UNVERIFIED.md).

Packages (anthropic, pinecone, redis, saq) are imported lazily so the offline suite needs none of them.
Check each provider's current documentation and pin versions before first use.
"""
from __future__ import annotations

import asyncio
import json
from collections.abc import AsyncIterator, Mapping, Sequence
from typing import Any

import httpx

from app.adapters.fakes import InMemoryCache, InMemoryLexicalStore, LexicalReranker
from app.adapters.inline_queue import InlineJobQueue
from app.config import RuntimeConfig, Settings
from app.container import Deps
from app.domain.errors import ProviderError, ProviderTimeout
from app.domain.models import Candidate, ChatRequest, ChatResponse, Citation, Usage


def _key(secret: Any, name: str) -> str:
    if secret is None:
        raise ProviderError(f"{name} is not set. Put it in backend/.env (see .env.example).", transient=False)
    return str(secret.get_secret_value())


class AnthropicChat:
    """ChatModel on the Anthropic Messages API with ``search_result`` blocks and citations (CE-10)."""

    def __init__(self, api_key: str, timeout: float = 120.0) -> None:
        import anthropic  # noqa: PLC0415

        self.client = anthropic.AsyncAnthropic(api_key=api_key, timeout=timeout, max_retries=2)

    def _payload(self, r: ChatRequest) -> dict[str, Any]:
        content: list[dict[str, Any]] = [
            {"type": "search_result", "source": b.source, "title": b.title,
             "content": [{"type": "text", "text": t} for t in b.content], "citations": {"enabled": True}}
            for b in r.evidence
        ]
        content.append({"type": "text", "text": r.question})  # question last (CE-09)
        messages = [*r.history, {"role": "user", "content": content}]
        # No temperature/top_p/top_k: not verified as accepted by these models. Effort set explicitly.
        return {"model": r.model, "max_tokens": r.max_tokens, "system": r.system, "messages": messages,
                "output_config": {"effort": r.effort}}

    async def complete(self, request: ChatRequest) -> ChatResponse:
        try:
            msg = await asyncio.wait_for(self.client.messages.create(**self._payload(request)), timeout=150)
        except TimeoutError as exc:
            raise ProviderTimeout("Anthropic request timed out") from exc
        except Exception as exc:  # noqa: BLE001
            raise ProviderError(f"Anthropic error: {type(exc).__name__}") from exc
        text, cites = "", []
        for block in msg.content:
            if getattr(block, "type", "") == "text":
                text += block.text
                for c in getattr(block, "citations", None) or []:
                    cites.append(Citation(block_index=getattr(c, "search_result_index", 0), cited_text=getattr(c, "cited_text", "")))
        u = msg.usage
        usage = Usage(input_tokens=u.input_tokens, output_tokens=u.output_tokens,
                      cache_read_tokens=getattr(u, "cache_read_input_tokens", 0) or 0,
                      cache_write_tokens=getattr(u, "cache_creation_input_tokens", 0) or 0)
        return ChatResponse(text=text, citations=cites, usage=usage, model=msg.model, stop_reason=msg.stop_reason or "")

    async def stream(self, request: ChatRequest) -> AsyncIterator[str]:  # type: ignore[override]
        async with self.client.messages.stream(**self._payload(request)) as s:
            async for t in s.text_stream:
                yield t


class AnthropicJudge:
    """JudgeModel (Opus). Uses plain text in, text out; the evaluator parses JSON."""

    def __init__(self, api_key: str, model: str) -> None:
        import anthropic  # noqa: PLC0415

        self.client, self.model = anthropic.AsyncAnthropic(api_key=api_key), model

    async def judge(self, prompt: str, *, schema_hint: str = "") -> str:
        msg = await self.client.messages.create(model=self.model, max_tokens=2000,
                                                messages=[{"role": "user", "content": prompt + schema_hint}])
        return "".join(getattr(b, "text", "") for b in msg.content)


async def _voyage_post(path: str, key: str, body: dict[str, Any], timeout: float) -> httpx.Response:
    """POST to Voyage, waiting and retrying on HTTP 429 (an account without a payment method is limited to 3 requests a minute)."""
    r: httpx.Response | None = None
    for attempt in range(5):
        async with httpx.AsyncClient(timeout=timeout) as c:
            r = await c.post(f"https://api.voyageai.com/v1/{path}", headers={"Authorization": f"Bearer {key}"}, json=body)
        if r.status_code != 429 or attempt == 4:
            break
        try:
            wait = float(r.headers.get("retry-after", "21"))
        except ValueError:
            wait = 21.0
        await asyncio.sleep(min(max(wait, 5.0), 65.0))
    assert r is not None
    return r


class VoyageEmbedding:
    """EmbeddingProvider on Voyage's REST API (voyage-code-4, 1024 dimensions)."""

    def __init__(self, api_key: str, model: str, dimension: int) -> None:
        self.model, self.dimension, self._key = model, dimension, api_key

    async def embed(self, texts: Sequence[str], *, kind: str = "document") -> list[list[float]]:
        out: list[list[float]] = []
        for i in range(0, len(texts), 64):
            r = await _voyage_post("embeddings", self._key, {"input": list(texts[i:i + 64]), "model": self.model, "input_type": kind,
                                                            "output_dimension": self.dimension}, 60)
            if r.status_code >= 400:
                raise ProviderError(f"Voyage embeddings HTTP {r.status_code}", transient=r.status_code in (429, 500, 502, 503))
            out += [d["embedding"] for d in r.json()["data"]]
        return out


class VoyageReranker:
    """Reranker on Voyage ``rerank-3`` (the caller falls back to the lexical reranker on failure)."""

    is_fallback = False

    def __init__(self, api_key: str, model: str) -> None:
        self.name, self._key = model, api_key

    async def rerank(self, query: str, candidates: Sequence[Candidate]) -> list[tuple[Candidate, float]]:
        r = await _voyage_post("rerank", self._key, {"query": query, "documents": [x.text for x in candidates], "model": self.name}, 30)
        if r.status_code >= 400:
            raise ProviderError(f"Voyage rerank HTTP {r.status_code}")
        return sorted(((candidates[d["index"]], d["relevance_score"]) for d in r.json()["data"]), key=lambda x: -x[1])


class PineconeStore:
    """VectorStore on one Pinecone index with a namespace per corpus version. Stores no chunk text."""

    def __init__(self, api_key: str, index_name: str) -> None:
        from pinecone import Pinecone  # noqa: PLC0415

        self.index = Pinecone(api_key=api_key).Index(index_name)

    async def upsert(self, namespace: str, items: Sequence[tuple[str, list[float], Mapping[str, Any]]]) -> None:
        batch = [{"id": i, "values": v, "metadata": dict(m)} for i, v, m in items]
        for k in range(0, len(batch), 100):
            await asyncio.to_thread(self.index.upsert, vectors=batch[k:k + 100], namespace=namespace)

    async def query(self, namespace: str, vector: list[float], top_k: int, flt: Mapping[str, Any] | None = None) -> list[tuple[str, float]]:
        res = await asyncio.to_thread(self.index.query, vector=vector, top_k=top_k, namespace=namespace, filter=dict(flt or {}) or None)
        return [(m["id"], m["score"]) for m in res["matches"]]

    async def count(self, namespace: str) -> int:
        stats = await asyncio.to_thread(self.index.describe_index_stats)
        return int(stats["namespaces"].get(namespace, {}).get("vector_count", 0))

    async def delete_namespace(self, namespace: str) -> None:
        await asyncio.to_thread(self.index.delete, delete_all=True, namespace=namespace)


class RedisCache:
    """Cache port on Redis with TTL and SET NX locks."""

    def __init__(self, url: str) -> None:
        import redis.asyncio as aioredis  # noqa: PLC0415

        self.r = aioredis.from_url(url)

    async def get(self, key: str) -> str | None:
        v = await self.r.get(key)
        return v.decode() if v else None

    async def set(self, key: str, value: str, ttl_seconds: int) -> None:
        await self.r.set(key, value, ex=ttl_seconds)

    async def delete(self, key: str) -> None:
        await self.r.delete(key)

    async def lock(self, key: str, ttl_seconds: int) -> bool:
        return bool(await self.r.set(f"lock:{key}", "1", nx=True, ex=ttl_seconds))

    async def unlock(self, key: str) -> None:
        await self.r.delete(f"lock:{key}")


class SaqQueue:
    """JobQueue on SAQ. The worker (app/jobs/worker.py) registers the handlers."""

    def __init__(self, url: str) -> None:
        from saq import Queue  # noqa: PLC0415

        self.queues: dict[str, Any] = {}
        self.url = url
        self._Queue = Queue

    def _q(self, name: str) -> Any:
        return self.queues.setdefault(name, self._Queue.from_url(self.url, name=name))

    async def enqueue(self, queue: str, job_id: str, payload: dict[str, Any]) -> None:
        await self._q(queue).enqueue("run_job", job_id=job_id, key=job_id, payload=json.dumps(payload))

    async def pending_ids(self) -> set[str]:
        out: set[str] = set()
        for q in self.queues.values():
            out |= {j.key for j in await q.info(jobs=True) if hasattr(j, "key")}
        return out


def build_real_deps(settings: Settings, config: RuntimeConfig, common: dict[str, Any]) -> Deps:
    """Assemble providers. Needs keys in backend/.env. The vector store is Pinecone; keyword search stays in-process
    until the PostgreSQL full-text adapter is verified (UNVERIFIED)."""
    from app.adapters.fakes import FakeEvaluator  # noqa: PLC0415

    voyage = _key(settings.voyage_api_key, "VOYAGE_API_KEY")
    anth = _key(settings.app_anthropic_api_key, "APP_ANTHROPIC_API_KEY")
    from app.adapters.budget import BudgetedChat, BudgetedEmbedding, BudgetedJudge, BudgetedReranker, SpendGuard  # noqa: PLC0415
    from app.adapters.ragas_adapter import RagasEvaluator  # noqa: PLC0415

    guard = SpendGuard(common["sessions"], config.spend_cap_usd)  # hard cap on every paid call; rebound to the live config below
    common["spend_guard"] = guard
    judge = BudgetedJudge(AnthropicJudge(anth, config.judge_model), guard, config.judge_model)
    try:
        evaluator: Any = RagasEvaluator(judge)
    except ImportError:
        evaluator = FakeEvaluator()
    deps = Deps(chat=BudgetedChat(AnthropicChat(anth), guard), judge=judge,
                embedder=BudgetedEmbedding(VoyageEmbedding(voyage, config.embedding_model, config.embedding_dimension), guard),
                reranker=BudgetedReranker(VoyageReranker(voyage, config.reranker), guard), fallback_reranker=LexicalReranker(),
                vector=PineconeStore(_key(settings.pinecone_api_key, "PINECONE_API_KEY"), settings.pinecone_index),
                lexical=InMemoryLexicalStore(),
                cache=RedisCache(settings.redis_url) if settings.redis_url else InMemoryCache(),
                queue=InlineJobQueue(), evaluator=evaluator, spend_guard=guard, **{k: v for k, v in common.items() if k != "spend_guard"})
    # Saving settings replaces ``deps.config``; read the cap and judge model from the live object, not the one captured at start-up.
    guard._cap = lambda: deps.config.spend_cap_usd
    judge._model = lambda: deps.config.judge_model
    return deps
