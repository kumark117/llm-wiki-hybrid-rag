"""Spend guard: a hard cap on all paid provider calls (default US$3), with a persistent ledger.

Every real adapter is wrapped. Before a call the guard checks ``spent + worst-case estimate <= cap`` and raises ``BudgetExceeded`` otherwise;
after the call it records the actual cost. Chat and judge prices come from ``domain/pricing.py`` (list prices from the design, to be re-checked).
Voyage prices below are ASSUMPTIONS chosen on the high side; they are marked ``estimated`` in the ledger. UNVERIFIED against invoices.
"""
from __future__ import annotations

from collections.abc import AsyncIterator, Sequence
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.db.models import SpendLedger
from app.domain.errors import BudgetExceeded
from app.domain.models import Candidate, ChatRequest, ChatResponse
from app.domain.ports import ChatModel, EmbeddingProvider, JudgeModel, Reranker
from app.domain.pricing import VOYAGE_EMBED_USD_PER_M, VOYAGE_RERANK_USD_PER_M, cost_usd, estimate_usd
from app.domain.tokens import count_tokens
from app.observability import ids


class SpendGuard:
    """Checks and records spend. ``cap`` is read through a callable so a settings change takes effect at once.

    A cost is never lost: if the ledger write fails (for example SQLite "database is locked" while the request's own session
    holds the write lock), the entry waits in ``_pending``, counts toward the cap immediately, and is written at the next chance.
    """

    def __init__(self, sessions: async_sessionmaker[AsyncSession], cap: Any) -> None:
        self.sessions, self._cap = sessions, cap
        self._pending: list[dict[str, Any]] = []

    @property
    def cap(self) -> float:
        return float(self._cap() if callable(self._cap) else self._cap)

    async def flush(self) -> int:
        """Try to write pending entries; returns how many are still waiting."""
        while self._pending:
            row = self._pending[0]
            try:
                async with self.sessions() as s:
                    s.add(SpendLedger(**row))
                    await s.commit()
            except Exception:  # noqa: BLE001 - locked or unavailable: keep it and retry later
                break
            self._pending.pop(0)
        return len(self._pending)

    def _pending_usd(self) -> float:
        return sum(float(r["usd"]) for r in self._pending)

    async def spent(self) -> float:
        await self.flush()
        try:
            async with self.sessions() as s:
                db = float((await s.execute(select(func.coalesce(func.sum(SpendLedger.usd), 0.0)))).scalar() or 0.0)
        except Exception:  # noqa: BLE001 - cannot read the ledger: be conservative, assume the cap is nearly used
            return self.cap
        return db + self._pending_usd()

    async def check(self, worst_case_usd: float, what: str) -> None:
        """Refuse the call if it could take the total past the cap."""
        spent = await self.spent()
        if spent + worst_case_usd > self.cap:
            raise BudgetExceeded(f"Spend cap of US${self.cap:.2f} reached: US${spent:.4f} spent, this {what} could cost up to US${worst_case_usd:.4f}. "
                                 "Raise spend_cap_usd in Settings if you want to continue.", {"spent": spent, "cap": self.cap})

    async def record(self, provider: str, model: str, purpose: str, usd: float, *, estimated: bool = False, tin: int = 0, tout: int = 0) -> None:
        """Record an actual cost. Never raises: the paid call already happened, so the cost must not be lost."""
        self._pending.append({"provider": provider, "model": model, "purpose": purpose, "usd": usd, "estimated": estimated,
                              "input_tokens": tin, "output_tokens": tout, "run_id": ids.get("run_id"), "job_id": ids.get("job_id")})
        await self.flush()

    async def summary(self) -> dict[str, Any]:
        await self.flush()
        async with self.sessions() as s:
            rows = (await s.execute(select(SpendLedger.provider, SpendLedger.purpose, func.sum(SpendLedger.usd), func.count()).group_by(SpendLedger.provider, SpendLedger.purpose))).all()
            est = float((await s.execute(select(func.coalesce(func.sum(SpendLedger.usd), 0.0)).where(SpendLedger.estimated.is_(True)))).scalar() or 0.0)
        pend = self._pending_usd()
        spent = sum(float(r[2] or 0) for r in rows) + pend
        return {"cap_usd": self.cap, "spent_usd": round(spent, 6), "remaining_usd": round(max(0.0, self.cap - spent), 6), "of_which_estimated_usd": round(est, 6),
                "pending_unwritten_usd": round(pend, 6),
                "by_purpose": [{"provider": r[0], "purpose": r[1], "usd": round(float(r[2] or 0), 6), "calls": r[3]} for r in rows]}


def _request_tokens(r: ChatRequest) -> int:
    return count_tokens(r.system + r.question + "".join(m["content"] for m in r.history) + "".join(" ".join(b.content) + b.title for b in r.evidence))


class BudgetedChat:
    """ChatModel wrapper: worst case = input tokens + all of ``max_tokens`` billed as output (thinking counts as output)."""

    def __init__(self, inner: ChatModel, guard: SpendGuard) -> None:
        self.inner, self.guard = inner, guard

    async def complete(self, request: ChatRequest) -> ChatResponse:
        await self.guard.check(estimate_usd(request.model, _request_tokens(request), request.max_tokens), f"{request.purpose} call")
        resp = await self.inner.complete(request)
        await self.guard.record("anthropic", resp.model or request.model, request.purpose, cost_usd(resp.model or request.model, resp.usage),
                                tin=resp.usage.input_tokens, tout=resp.usage.output_tokens + resp.usage.thinking_tokens)
        return resp

    def stream(self, request: ChatRequest) -> AsyncIterator[str]:
        return self.inner.stream(request)  # not used by the graph (citations need the full response)


class BudgetedJudge:
    """JudgeModel wrapper: the reply length is unknown, so the worst case assumes 2,000 output tokens (the adapter's max)."""

    def __init__(self, inner: JudgeModel, guard: SpendGuard, model: Any) -> None:
        self.inner, self.guard, self._model = inner, guard, model

    async def judge(self, prompt: str, *, schema_hint: str = "") -> str:
        model = self._model() if callable(self._model) else self._model
        tin = count_tokens(prompt + schema_hint)
        await self.guard.check(estimate_usd(model, tin, 2000), "judge call")
        out = await self.inner.judge(prompt, schema_hint=schema_hint)
        await self.guard.record("anthropic", model, "judge", estimate_usd(model, tin, count_tokens(out) + 50), tin=tin, tout=count_tokens(out))
        return out


class BudgetedEmbedding:
    """EmbeddingProvider wrapper using an assumed, high Voyage price (marked estimated in the ledger)."""

    def __init__(self, inner: EmbeddingProvider, guard: SpendGuard) -> None:
        self.inner, self.guard = inner, guard
        self.model, self.dimension = inner.model, inner.dimension

    async def embed(self, texts: Sequence[str], *, kind: str = "document") -> list[list[float]]:
        tokens = sum(count_tokens(t) for t in texts)
        usd = tokens * VOYAGE_EMBED_USD_PER_M / 1_000_000
        await self.guard.check(usd, f"embedding of {len(texts)} texts")
        out = await self.inner.embed(texts, kind=kind)
        await self.guard.record("voyage", self.model, f"embed_{kind}", usd, estimated=True, tin=tokens)
        return out


class BudgetedReranker:
    """Reranker wrapper (assumed high price). A refused call raises, and the query falls back to the free lexical reranker."""

    def __init__(self, inner: Reranker, guard: SpendGuard) -> None:
        self.inner, self.guard = inner, guard
        self.name, self.is_fallback = inner.name, getattr(inner, "is_fallback", False)

    async def rerank(self, query: str, candidates: Sequence[Candidate]) -> list[tuple[Candidate, float]]:
        tokens = count_tokens(query) * len(candidates) + sum(c.tokens for c in candidates)
        usd = tokens * VOYAGE_RERANK_USD_PER_M / 1_000_000
        await self.guard.check(usd, "rerank")
        out = await self.inner.rerank(query, candidates)
        await self.guard.record("voyage", self.name, "rerank", usd, estimated=True, tin=tokens)
        return out
