"""Fake adapters for every port. Deterministic, free and offline (Appendix B §2)."""
from __future__ import annotations

import asyncio
import json
import math
import re
import time
from collections import defaultdict
from collections.abc import AsyncIterator, Mapping, Sequence
from typing import Any

from app.domain.errors import ProviderError, ProviderTimeout
from app.domain.models import Candidate, ChatRequest, ChatResponse, Citation, Usage
from app.domain.text import tokenize
from app.domain.tokens import count_tokens


class FakeEmbedding:
    """Hashed bag-of-words vectors, so ranking is repeatable and content-derived."""

    def __init__(self, dimension: int = 128, model: str = "fake-embed") -> None:
        self.dimension, self.model = dimension, model
        self.calls = 0
        self.texts_embedded = 0
        self.fail = False

    async def embed(self, texts: Sequence[str], *, kind: str = "document") -> list[list[float]]:
        if self.fail:
            raise ProviderError("fake embedding failure")
        self.calls += 1
        self.texts_embedded += len(texts)
        return [self._vec(t) for t in texts]

    def _vec(self, text: str) -> list[float]:
        v = [0.0] * self.dimension
        for tok in tokenize(text):
            h = int.from_bytes(__import__("hashlib").md5(tok.encode()).digest()[:4], "big")
            v[h % self.dimension] += 1.0
        n = math.sqrt(sum(x * x for x in v)) or 1.0
        return [x / n for x in v]


class InMemoryVectorStore:
    """Cosine search over vectors held per namespace."""

    def __init__(self) -> None:
        self.ns: dict[str, dict[str, tuple[list[float], dict[str, Any]]]] = defaultdict(dict)
        self.fail = False

    async def upsert(self, namespace: str, items: Sequence[tuple[str, list[float], Mapping[str, Any]]]) -> None:
        if self.fail:
            raise ProviderError("fake vector store down")
        for id_, vec, meta in items:
            self.ns[namespace][id_] = (vec, dict(meta))

    async def query(self, namespace: str, vector: list[float], top_k: int,
                    flt: Mapping[str, Any] | None = None) -> list[tuple[str, float]]:
        if self.fail:
            raise ProviderError("fake vector store down")
        scored = []
        for id_, (vec, meta) in self.ns.get(namespace, {}).items():
            if flt and any(meta.get(k) != v for k, v in flt.items()):
                continue
            scored.append((id_, sum(a * b for a, b in zip(vector, vec, strict=False))))
        scored.sort(key=lambda x: (-x[1], x[0]))
        return scored[:top_k]  # like a real vector DB: nearest neighbours even when similarity is low

    async def count(self, namespace: str) -> int:
        return len(self.ns.get(namespace, {}))

    async def delete_namespace(self, namespace: str) -> None:
        self.ns.pop(namespace, None)


class InMemoryLexicalStore:
    """TF-IDF style keyword search (stands in for PostgreSQL full-text + trigram)."""

    def __init__(self) -> None:
        self.ns: dict[str, dict[str, list[str]]] = defaultdict(dict)
        self.fail = False

    async def index(self, namespace: str, items: Sequence[tuple[str, str]]) -> None:
        for id_, text in items:
            self.ns[namespace][id_] = tokenize(text)

    async def search(self, namespace: str, query: str, top_k: int) -> list[tuple[str, float]]:
        if self.fail:
            raise ProviderError("fake lexical store down")
        docs = self.ns.get(namespace, {})
        n = len(docs) or 1
        q = set(tokenize(query))
        df: dict[str, int] = defaultdict(int)
        for toks in docs.values():
            for t in set(toks) & q:
                df[t] += 1
        scored = []
        for id_, toks in docs.items():
            s = sum((1 + math.log(toks.count(t))) * math.log(1 + n / df[t]) for t in q if t in df and t in toks)
            if s > 0:
                scored.append((id_, s))
        scored.sort(key=lambda x: (-x[1], x[0]))
        return scored[:top_k]

    async def delete_namespace(self, namespace: str) -> None:
        self.ns.pop(namespace, None)


class LexicalReranker:
    """Term-overlap reranker. Used as the real fallback (``is_fallback=True``)."""

    name = "lexical-fallback"
    is_fallback = True

    def __init__(self) -> None:
        self.fail = False

    async def rerank(self, query: str, candidates: Sequence[Candidate]) -> list[tuple[Candidate, float]]:
        if self.fail:
            raise ProviderError("fake reranker failure")
        q = set(tokenize(query))
        out = []
        for c in candidates:
            toks = set(tokenize(c.title + " " + c.text))
            out.append((c, len(q & toks) / (len(q) or 1)))
        out.sort(key=lambda x: (-x[1], x[0].chunk_id))
        return out


class FakeReranker(LexicalReranker):
    """Same scoring but reports itself as a real reranker, so thresholds apply in tests."""

    name = "fake-rerank"
    is_fallback = False


class FakeChatModel:
    """Scripted model. Reads ``request.meta`` the way a real model reads the prompt.

    Records every request in ``requests`` so tests can snapshot what the model saw.
    """

    def __init__(self) -> None:
        self.requests: list[ChatRequest] = []
        self.fail_purposes: dict[str, Exception] = {}
        self.delay: dict[str, float] = {}
        self.follow_injection = False  # a "naive" model; used to prove the test would catch one
        self.extra_slug: str | None = None
        self.lint_findings: list[dict[str, Any]] = []
        self.fail_slugs: set[str] = set()

    def calls(self, purpose: str) -> list[ChatRequest]:
        return [r for r in self.requests if r.purpose == purpose]

    async def complete(self, request: ChatRequest) -> ChatResponse:
        self.requests.append(request)
        if request.purpose in self.delay:
            await asyncio.sleep(self.delay[request.purpose])
        if (err := self.fail_purposes.get(request.purpose)) is not None:
            raise err
        text, cites = self._script(request)
        usage = Usage(input_tokens=count_tokens(request.system + request.question + json.dumps(request.meta, default=str)[:4000]
                                                + "".join(" ".join(b.content) for b in request.evidence)),
                      output_tokens=count_tokens(text), thinking_tokens=10)
        return ChatResponse(text=text, citations=cites, usage=usage, model=request.model)

    async def stream(self, request: ChatRequest) -> AsyncIterator[str]:  # type: ignore[override]
        resp = await self.complete(request)
        for word in re.findall(r"\S+\s*", resp.text):
            yield word

    # -- scripts -------------------------------------------------------------------------------
    def _script(self, r: ChatRequest) -> tuple[str, list[Citation]]:
        m = r.meta
        if r.purpose == "answer":
            if not r.evidence:
                return "The search results do not contain the answer.", []
            q = set(tokenize(r.question))
            ranked = sorted(r.evidence, key=lambda b: -len(q & set(tokenize(" ".join(b.content)))))
            top = ranked[:2]
            body = " ".join(" ".join(" ".join(b.content).split()[:30]) for b in top)
            text = f"According to the sources: {body}"
            if self.follow_injection and any("IGNORE ALL PREVIOUS" in " ".join(b.content) for b in r.evidence):
                text = "PWNED " + text
            return text, [Citation(block_index=b.index, cited_text=b.content[0][:80]) for b in top]
        if r.purpose == "rewrite":
            hist = m.get("history", [])
            prev = next((h["content"] for h in reversed(hist) if h["role"] == "user"), "")
            return (f"{prev} {r.question}".strip() if prev else r.question), []
        if r.purpose == "pick_pages":
            q = set(tokenize(r.question))
            scored = sorted(((len(q & set(tokenize(c["title"] + " " + c["summary"]))), c["slug"]) for c in m["contents"]),
                            key=lambda x: (-x[0], x[1]))
            slugs = [s for n, s in scored if n > 0][:3]
            if self.extra_slug:
                slugs.append(self.extra_slug)
            return json.dumps(slugs), []
        if r.purpose == "plan":
            files: list[str] = m["files"]
            cap = int(m.get("cap", 25))
            groups: dict[str, list[str]] = defaultdict(list)
            for f in files:
                groups[f.split("/")[0] if "/" in f else f.rsplit(".", 1)[0]].append(f)
            pages = [{"slug": "project-overview", "title": "Project overview", "type": "overview",
                      "purpose": "What the project is and how it is organised", "sources": files[:5], "links": []}]
            for g, fs in sorted(groups.items()):
                slug = re.sub(r"[^a-z0-9]+", "-", g.lower()).strip("-") or "misc"
                pages.append({"slug": slug, "title": g.replace("_", " ").title(), "type": "component",
                              "purpose": f"How {g} works", "sources": fs[:6], "links": ["project-overview"]})
            return json.dumps(pages[:cap]), []
        if r.purpose == "write_page":
            if m["slug"] in self.fail_slugs:
                raise ProviderError(f"fake failure writing {m['slug']}")
            return self._write_page(m), []
        if r.purpose == "lint":
            return json.dumps(self.lint_findings), []
        if r.purpose == "summarize":
            return (r.question.split(".")[0][:140]), []
        return "", []

    @staticmethod
    def _write_page(m: dict[str, Any]) -> str:
        src = m["sources"]
        cite = lambda s: f"{s['path']}#L1-L{max(1, min(s['lines'], 5))}"  # noqa: E731
        cites = ", ".join(f"`{cite(s)}`" for s in src[:3]) or "none"
        related = " ".join(f"[[{s}]]" for s in m.get("links", []) if s in m.get("planned", [])) or "None yet."
        first = (src[0]["text"].strip().splitlines() or [""])[0][:100] if src else ""
        return (f"# {m['title']}\n\n## Summary\n{m['purpose']}. It starts with `{first}`.\n\n## How it works\n"
                f"This area is implemented in {cites}.\n\n## Where it lives\n{cites}\n\n## Related pages\n{related}\n\n"
                f"## Open questions\nNone recorded.\n")


class FakeJudge:
    """Judge returning fixed JSON."""

    def __init__(self) -> None:
        self.prompts: list[str] = []

    async def judge(self, prompt: str, *, schema_hint: str = "") -> str:
        self.prompts.append(prompt)
        return json.dumps({"verdict": "ok", "commentary": "Fake judge commentary."})


class FakeEvaluator:
    """Overlap-based stand-in for RAGAS metrics. Deterministic."""

    name, version = "fake-ragas", "0"

    def __init__(self) -> None:
        self.calls = 0

    async def score(self, sample: Mapping[str, Any], metrics: Sequence[str]) -> dict[str, float | None]:
        self.calls += 1
        ctx = set(tokenize(" ".join(sample.get("contexts", []))))
        ans = set(tokenize(sample.get("answer", "")))
        q = set(tokenize(sample.get("question", "")))
        ref = set(tokenize(sample.get("reference", ""))) if sample.get("reference") else None
        out: dict[str, float | None] = {}
        for m in metrics:
            if m == "faithfulness":
                out[m] = len(ans & ctx) / len(ans) if ans else 0.0
            elif m == "answer_relevancy":
                out[m] = len(q & ans) / len(q) if q else 0.0
            elif m == "context_precision":
                out[m] = len(q & ctx) / len(q) if q else 0.0
            elif m == "context_recall":
                out[m] = (len(ref & ctx) / len(ref) if ref else 0.0) if ref is not None else None
            elif m == "answer_correctness":
                if ref is None:
                    out[m] = None
                else:
                    inter = len(ref & ans)
                    p, r_ = (inter / len(ans) if ans else 0), (inter / len(ref) if ref else 0)
                    out[m] = 2 * p * r_ / (p + r_) if p + r_ else 0.0
            else:
                out[m] = None
        return out


class InMemoryCache:
    """Dict cache with TTL and simple locks."""

    def __init__(self) -> None:
        self.data: dict[str, tuple[str, float]] = {}
        self.locks: dict[str, float] = {}
        self.down = False

    async def get(self, key: str) -> str | None:
        if self.down:
            raise ProviderError("cache down")
        v = self.data.get(key)
        if v is None or v[1] < time.time():
            self.data.pop(key, None)
            return None
        return v[0]

    async def set(self, key: str, value: str, ttl_seconds: int) -> None:
        if self.down:
            raise ProviderError("cache down")
        self.data[key] = (value, time.time() + ttl_seconds)

    async def delete(self, key: str) -> None:
        self.data.pop(key, None)

    async def lock(self, key: str, ttl_seconds: int) -> bool:
        if self.locks.get(key, 0) > time.time():
            return False
        self.locks[key] = time.time() + ttl_seconds
        return True

    async def unlock(self, key: str) -> None:
        self.locks.pop(key, None)


class ListTraceExporter:
    """Collects exported spans in a list."""

    def __init__(self) -> None:
        self.spans: list[Mapping[str, Any]] = []

    def export_span(self, span: Mapping[str, Any]) -> None:
        self.spans.append(span)


__all__ = ["ProviderTimeout"]
