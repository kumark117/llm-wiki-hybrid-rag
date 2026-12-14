# Unverified — written but never run against a real service

Nothing in this list was executed. The offline suite uses fakes only. Verify each item when keys exist
(see "Adding your keys" in `docs/PROGRESS.md`).

| Area | File | What is unverified |
|---|---|---|
| Anthropic chat | `backend/app/adapters/real.py` `AnthropicChat` | `search_result` block shape, citation parsing, `output_config.effort` field name, thinking/`max_tokens` headroom, model ids `claude-sonnet-5-5` / `claude-opus-5-5` / `claude-haiku-5-5`, streaming, which sampling params are accepted (none are sent) |
| Judge | `real.py` `AnthropicJudge` | Opus call and plain-text reply |
| RAGAS spike (M1.0) | `backend/scripts/ragas_spike.py`, `app/adapters/ragas_adapter.py` | Not run. `RagasEvaluator` only records the version of an installed `ragas`; scoring is done by our judge wrapper (design §9.2 fallback). Whether RAGAS itself works with Opus 5.5 is unknown; ragas is not installed |
| Voyage | `real.py` `VoyageEmbedding`, `VoyageReranker` | REST endpoints, `output_dimension`, `input_type`, response shape, `rerank-3` / `voyage-code-4` availability |
| Pinecone | `real.py` `PineconeStore` | Index creation (not done), namespace delete, metadata filters, `describe_index_stats` shape |
| Redis | `real.py` `RedisCache`; compose `redis` | Never started (Docker daemon was off) |
| SAQ | `real.py` `SaqQueue`; `backend/app/jobs/worker.py` | Queue/worker API, Windows behaviour, scheduling |
| PostgreSQL | `app/db/triggers.py` (PG branch), Alembic on PG, partial unique indexes, full-text/trigram | All tests ran on SQLite. Keyword search is an in-process fake (`InMemoryLexicalStore`); the PostgreSQL tsvector/pg_trgm adapter is not written |
| Docker Compose | `docker-compose.yml` | Never started |
| Package versions | `docs/versions.md` | Only versions of installed packages were recorded; provider SDK versions were not looked up (no network checks done) |
| import-linter | `pyproject.toml` contracts | Cannot run here (blocked DLL); replaced by `tests/test_architecture.py` |
| mypy | — | Blocked by application control; pyright used instead |
| Streaming | `rag/graph.py: generate` | Tokens are emitted after the complete reply (citations need the full response). `ChatModel.stream` exists on the port and in `AnthropicChat` but is not used by the graph |
| Prompt caching (CE-14) | `real.py` | No `cache_control` is sent yet; nothing to verify without a key. Listed as planned in `docs/context-register.md` |
| Embedding rebuild (§7.6) | `routes/settings.py` | Embedding model/dimension changes are stored as a pending configuration; the rebuild job that re-embeds the repository and Wiki into new namespaces was **not built** |
| Cache lock / Redis | `adapters/real.py RedisCache` | Single-flight lock semantics (SET NX EX) never run against Redis |
| Browser UI | `frontend/` | Type-checked (`tsc`) and `next build` succeeds, but no page was ever opened or clicked in a browser; no UI/E2E tests exist (Appendix B level "E2E" is not built). Glass fallbacks, keyboard use and contrast are untested |
| SSE live tail / EventSource | `app/logs/page.tsx`, `routes/observability.py` | The generator and listeners are unit-tested; the browser EventSource path was not exercised |
| Postgres-only features | `db/triggers.py`, `jobs/reconciler.py` | Partial unique index, `FOR UPDATE SKIP LOCKED`, PG trigger functions, `percentile_cont`/partitioning (replaced by Python percentile) never ran |
| M1.4 | — | Skipped by instruction: golden records and Wiki review are yours. A format + validator exists (`scripts/validate_golden.py`) |
| Spend guard | `adapters/budget.py`, `domain/pricing.py` | Logic is unit-tested with fakes. The worst-case estimates and the Voyage embed/rerank prices are assumptions; actual invoices were never compared. Anthropic list prices come from the design (checked 13 Dec 2026): re-check |

## Verified against real services (2026-12-14)
Run by hand with tiny calls; total spend about US$0.03 of the US$3 cap (see `GET /api/v1/spend`).
- **Anthropic chat** (`AnthropicChat`): `search_result` blocks, citations and `output_config.effort` accepted by `claude-sonnet-5-5`.
- **Voyage embeddings** (`voyage-code-4`, 1024 dimensions) and **rerank** (`rerank-3`).
- **Pinecone** plain dense index (1024, cosine): upsert, query, count, delete-namespace. An index with a *document schema* (integrated
  embedding model) rejects vector writes; create a plain index (manual configuration) instead.
- **End to end**: startup restore re-embedded the 59 chunks of `repo-vecdb-query-rag-ai` into Pinecone; one `vector_only` question
  returned a cited answer.
- Environment: this laptop's policy now blocks the venv's `python.exe`; run with uv's base interpreter and
  `PYTHONPATH=.venv/Lib/site-packages;.` instead of `uv run`. Redis is not installed or running (`REDIS_URL` blank, in-memory cache).

Still unverified: Opus judge, RAGAS, Wiki build with a real model, hybrid mode, PostgreSQL, Redis, SAQ, true streaming.

### Added later the same day
- **Opus 5.5 judge through the evaluator** (`scripts/ragas_spike.py`, 3 samples x 5 metrics = 15 calls, US$0.017): scores were sensible
  (correct answer 1.0; unsupported claim faithfulness 0.0; reference-based metrics return none without a reference). Note this is our
  judge-wrapper evaluator, not the `ragas` package itself, which is not installed.
- **Wiki build with the real model**: 15 pages planned and written (US$0.24), all passed the no-model verification; approved and
  live. The model lint also ran once.
- Fixed from live runs: the spend guard could lose a ledger write under SQLite locking (now queued and counted at once); model JSON
  replies in code fences (tolerant `extract_json`).
Still unverified: the golden-set comparison on real providers (`hybrid` mode), PostgreSQL, Redis, SAQ, true streaming.

### First real comparison (2026-12-14)
32 draft golden records (written by Claude, not yet reviewed by the owner) x `vector_only` / `hybrid`, Wiki of 15 generated + 3 seeded pages,
judge Opus 5.5 via the judge-wrapper evaluator v2, metrics faithfulness / context_recall / answer_correctness. Verdict: **pass**
(faithfulness +0.29, context recall +0.22, answer correctness +0.05 with intervals above 0). Total cost about US$2.4.
- The v1 correctness prompt scored correct, longer answers about 0.2; v2 ("extra correct detail is fine") re-judged the stored answers
  (`scripts/rejudge_correctness.py`); v1 scores are kept as `answer_correctness_v1`.
- Caveat: the golden set and the three seed pages were written by the same author from the same reading of the repo; the owner chose not to edit the golden set.
- Voyage needs a payment method on the account (otherwise 3 requests a minute); 429s are now retried with a wait.
