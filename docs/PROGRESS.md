# Progress

Owner override (13 Dec 2026): build M1.0–M1.3, M1.5, M2.1–M2.3 without approval stops; skip M1.4 (owner's content work);
fakes only; no paid calls, no Pinecone index, nothing sent to providers.

## Done
- **M1.0** skeleton: ports + fakes, config, Alembic, IDs/logs/redaction/spans, login+CSRF, Next.js glass shell, `check.sh`. 17 tests green. RAGAS spike: code written (judge wrapper), NOT run (no key) — see UNVERIFIED.md.
(updated after each milestone)

- **M1.1** ingestion: scan/chunk/secret-scan/golden-guard/cached embeddings/new namespace/verify/activate, dry run, job runner+worker, settings API. 33 tests green.

- **M1.2** Wiki: seed, versions, two-phase publish, links/backlinks, `wiki_audit` (append-only), Wiki + Wiki Activity screens. 45 tests green.

- **M1.2b** builder: rulebook, plan+estimate+edit, per-page writing, no-model verification, review queue, approve/reject. 58 tests green.

- **M1.3** query: both agents, fusion/dedup/rerank, contents-list pick, link expansion, citation follow, budget, manifest, SSE, Ask + Context Inspector, context-register tests. 82 tests green.

- **M1.5** measure: golden format + validator + import/export/freeze, pinned-snapshot comparison, bootstrap report + verdicts, baseline promotion, Evaluation screen. 97 tests green (M1 acceptance items are demonstrated with fakes; real-provider parts are in UNVERIFIED.md).

- **M2.1** result cache (5 states, key fields, degraded never cached, single-flight), reconciler + cancel/retry, cleanup dry-run, rollback, Jobs/Repository/Settings screens. 121 tests green at 15:32.

## Decisions
- Tests run on SQLite (aiosqlite) because the Docker daemon was off and RAM is ~6 GB with <1 GB free. PostgreSQL-specific parts are listed in UNVERIFIED.md.
- `uv run pytest` and mypy / import-linter are blocked by Windows application control: use `python -m pytest`, pyright, and `tests/test_architecture.py`.
- Keyword search is an in-memory fake behind the `LexicalStore` port; PostgreSQL full-text adapter is not built.
- Branch per milestone, each created from the previous one; nothing merged to `main`.
- Chunking runs in `asyncio.to_thread`, not a process pool (simpler on Windows; revisit if CPU-bound on big repos).
- Transient provider errors retry immediately up to `max_attempts` (3); backoff is not implemented in the in-process worker.
