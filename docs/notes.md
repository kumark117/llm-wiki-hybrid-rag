# Appendix C — PostgreSQL and process notes

## C.1 PostgreSQL usage

Version 2.0 · brief summary · Design spec v2.0 · 13 December 2026

PostgreSQL is the **source of truth**. Redis can be wiped and Pinecone can be rebuilt; neither holds the only copy of business data. Proposed features below are design choices, not yet implemented.

### Highlights

| **Feature**                       | **How this project uses it**                                                  | **Benefit**                                          |
|-----------------------------------|-------------------------------------------------------------------------------|------------------------------------------------------|
| Full-text search (tsvector + GIN) | Generated search column on chunks; keyword half of retrieval                  | One store shared by API and worker                   |
| pg_trgm indexes                   | Matching identifiers and file paths such as getUserById                       | Finds code names that word stemming misses           |
| Partial unique indexes            | One active index version per repository; one running ingestion per repository | Rules enforced by the database                       |
| Transactions                      | Wiki publish: swap indexed version and bump wiki_revision together            | No half-published state                              |
| Immutable version rows            | Trigger refuses changes to Wiki version content and frozen datasets           | Reliable history and rollback                        |
| UNIQUE + ON CONFLICT              | Chunk IDs, idempotency keys, evaluation keys                                  | Safe retries, no duplicate paid work                 |
| Advisory locks                    | Serialise ingestion per repository                                            | No extra lock service                                |
| FOR UPDATE SKIP LOCKED            | Reconciler claims stuck jobs                                                  | No two processes take the same job                   |
| JSONB                             | Configuration snapshots, context manifests, span attributes                   | Flexible detail, still queryable                     |
| Range partitioning by day + BRIN  | log_events and spans                                                          | Cheap time filters; retention by dropping partitions |
| Recursive query                   | Build the span tree for the trace waterfall                                   | Trace view straight from SQL                         |
| percentile_cont                   | p50 / p95 latency cards                                                       | Dashboard without a metrics server                   |

### Table groups

| **Group**           | **Tables**                                                                                                                                                         |
|---------------------|--------------------------------------------------------------------------------------------------------------------------------------------------------------------|
| Identity and config | users, sessions, projects, project_settings, configuration_versions                                                                                                |
| Repository          | repositories, ingestion_profiles, index_versions, source_files, chunks, embedding_cache                                                                            |
| Wiki                | wiki_spaces, wiki_documents, wiki_document_versions, wiki_index_records, wiki_snapshots, wiki_links, page_sources, wiki_build_runs, wiki_lint_findings, wiki_audit |
| Jobs                | background_jobs, ingestion_jobs, ingestion_job_events                                                                                                              |
| Query               | conversations, query_runs, query_sources, context_manifests, query_feedback, cache_entries                                                                         |
| Evaluation          | golden_datasets, golden_dataset_versions, golden_dataset_items, evaluation_runs, evaluation_results, evaluation_item_results                                       |
| Observability       | log_events, spans, trace_references, audit_events                                                                                                                  |

### Cautions

- PostgreSQL ranking (ts_rank_cd) is **not BM25**. Rank fusion reduces the effect; measure keyword search on the golden set.

- A unique constraint on a partitioned table must include the partition key.

- embedding_cache and chunk text grow with each index version; the cleanup job must prune versions no query run refers to.

### Operations

- Alembic migrations; no manual schema changes.

- Async driver with a small connection pool per process (each connection is a server process).

- Back up with pg_dump, especially Wiki pages, golden datasets and evaluation results.

- Bound to 127.0.0.1; a least-privilege application role separate from the migration role.


## C.2 Processes, threads and IPC

Version 2.0 · brief summary · Design spec v2.0 · 13 December 2026

### Processes

| **Process**                  | **Concurrency inside it**                                   | **Role**                                              |
|------------------------------|-------------------------------------------------------------|-------------------------------------------------------|
| Next.js (Node.js)            | One event loop; libuv thread pool for file and DNS work     | Serves the UI                                         |
| FastAPI (uvicorn, 1 process) | One asyncio event loop; thread pool for blocking calls      | API, query graph, SSE                                 |
| SAQ worker                   | One asyncio loop with limited concurrent jobs per queue     | Ingest, index, wiki (build, scheduled lint), evaluate |
| Worker process pool          | Separate OS processes, sized to CPU cores                   | Parsing, chunking, secret scan                        |
| PostgreSQL                   | One server process per connection plus background processes | Durable data                                          |
| Redis                        | Single thread executes commands; helper threads for I/O     | Queue, pub/sub, cache                                 |
| Langfuse (optional)          | Its own containers; off on the 8 GB demo laptop             | External trace viewer                                 |

### Threads and async rules

- Waiting on network or database: **async** on the event loop. The two retrieval agents run as concurrent tasks, not threads.

- A blocking library call: **thread pool** (asyncio.to_thread), so the loop stays responsive.

- Heavy CPU work: **process pool**, because Python threads contend for the interpreter lock.

- Never share a database session between concurrent tasks.

### Inter-process communication

| **From → to**            | **Mechanism**              | **Carries**                                                      |
|--------------------------|----------------------------|------------------------------------------------------------------|
| Browser → Next.js        | HTTP on localhost          | Pages and assets                                                 |
| Browser ↔ FastAPI        | HTTP (REST) and SSE        | Requests; streamed stages, tokens, job progress                  |
| API → worker             | Redis-backed queue         | Job ID, trace context                                            |
| Worker → API             | Redis pub/sub              | Progress events (may be lost; status is re-read from PostgreSQL) |
| API, worker ↔ PostgreSQL | TCP                        | Records; the durable truth                                       |
| Worker ↔ process pool    | OS pipes, pickled messages | File batches and chunks                                          |
| API, worker → providers  | HTTPS                      | Anthropic, Voyage, Pinecone                                      |

No shared memory is used.

### Correlation across boundaries

request_id, run_id, job_id and the trace context live in contextvars inside a process. asyncio tasks and to_thread copy them; a **process pool and the job queue do not**, so they are passed explicitly in each message.

### Shutdown and recovery

- On shutdown the worker stops taking jobs and finishes or checkpoints current batches.

- Running jobs have a heartbeat; a reconciler recovers expired ones and re-enqueues lost queued rows.


