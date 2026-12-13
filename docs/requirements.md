# Appendix D — Requirements specification 1.1

**Document ID:** REQ_LLMWiki_vecdb_RAG.Spec  
**Version:** 1.1  
**Status:** Draft revision, pending owner review  
**Deployment:** Localhost-only development application  
**Primary objective:** Enhance an existing vector-database RAG system with a maintainable, project-specific LLM Wiki retrieval layer.

## Changes in version 1.1

- Added a measurable hybrid-versus-vector-only comparison (RAG-013, EVAL-014).
- Split P0 into milestones M1 and M2 (section 7.0).
- Added optional LLM-assisted Wiki maintenance (WIKI-013 to WIKI-016, P1).
- Added reuse of the existing RAG system (ING-011).
- Defined the publish rule: only published Wiki versions are retrievable (WIKI-011 is now P0).
- Added security requirements (SEC-001 to SEC-003) and cross-source deduplication (RAG-014).

## 1. Purpose and vision

Build a full-stack application that combines two complementary knowledge sources:

1.  **Vector DB retrieval (Agent 1):** retrieves relevant chunks from an indexed source-code repository and other configured project material.


1.  **LLM Wiki retrieval (Agent 2):** retrieves curated, evolving project knowledge from an LLM Wiki, initially seeded with the project’s README, requirements specification, and design specification.

The application will combine, rerank, and use the retrieved evidence to answer user questions through a RAG pipeline. It will provide administration workflows for ingestion and Wiki management, user-facing query and evaluation workflows, observability, and reproducible quality evaluation.

The LLM Wiki is a curated knowledge layer, not merely another name for the vector index. It should retain readable source documents, metadata, versions, provenance, and links to the project artifacts from which knowledge was derived.

## 2. Goals

- Improve answer relevance and context coverage by combining repository-vector retrieval with LLM Wiki retrieval.


- Make Wiki documents manageable through a dedicated UI and API.


- Support repeatable repository ingestion and Wiki initialization/update workflows.


- Measure retrieval and answer quality using RAGAS.


- Show, on a fixed golden dataset, that hybrid retrieval outperforms vector-only retrieval (see EVAL-014).


- Provide an administrator-managed golden evaluation dataset.


- Let users evaluate actual query/answer results, while avoiding duplicate evaluation work for identical inputs.


- Provide end-to-end tracing and searchable logs across the UI, API, background jobs, retrieval agents, and LLM calls.


- Keep the first release local-only, simple to run, and suitable for iterative development.

## 3. Out of scope for the initial release

- Public cloud deployment, multi-region operation, or production high availability.


- Multi-tenant SaaS, external customer accounts, and public registration.


- Distributed deployment or Kubernetes.


- Automatic unrestricted rewriting of source-code repositories.


- Training or fine-tuning foundation models.


- Guaranteeing that generated answers are factually correct; the system must instead expose evidence, measure quality, and communicate uncertainty.


- Replacing the existing vector database unless an explicit implementation decision requires it.

## 4. Users and roles

### 4.1 Administrator

An administrator can:

- Configure repository paths, parsers, chunking, embedding model/provider, vector index, retrieval settings, reranking, and RAG settings.


- Start, inspect, cancel where safe, and rerun ingestion jobs.


- Create and initialize an LLM Wiki.


- Create, edit, version, archive, restore, and delete Wiki documents subject to dependency and audit rules.


- View ingestion history, Wiki history, system health, traces, and logs.


- Create and maintain the golden query-and-reference dataset.


- Configure and run RAGAS evaluation suites.


- Review evaluation reports and compare runs.

### 4.2 User

A user can:

- Submit a question to the RAG application.


- View the answer, supporting sources, retrieval breakdown, and relevant Wiki references.


- Inspect the query’s execution trace and status at an appropriate level.


- Run or request RAGAS evaluation for a completed query/answer result, subject to configured permissions.


- View their previous queries and evaluations within the local application.

For the localhost MVP, authentication may be implemented as a simple local role-selection/login mechanism. The application must still enforce role authorization in the backend; hiding UI controls alone is not authorization.

## 5. Proposed technology stack

| **Layer**               | **Technology**                                                                                                                 |
|-------------------------|--------------------------------------------------------------------------------------------------------------------------------|
| Frontend                | Next.js, React, TypeScript                                                                                                     |
| UI styling              | Tailwind CSS or equivalent; glassmorphism design system                                                                        |
| Backend API             | Python, FastAPI, Pydantic                                                                                                      |
| Relational persistence  | PostgreSQL                                                                                                                     |
| Cache and job broker    | Redis                                                                                                                          |
| Vector retrieval        | Existing vector database and index; adapter-based integration                                                                  |
| Orchestration           | LangChain and LangGraph                                                                                                        |
| LLM/application tracing | LangSmith and/or Langfuse                                                                                                      |
| Evaluation              | RAGAS                                                                                                                          |
| Testing                 | Pytest, frontend test framework, API/integration tests                                                                         |
| Local runtime           | Docker Compose recommended for PostgreSQL, Redis, and optional observability services; app itself accessible only on localhost |

Use provider/model adapters so that the embedding model, chat model, reranker, and vector database can be changed through configuration without rewriting core business logic.

## 6. High-level architecture

### 6.1 Main components

1.  **Next.js UI**
    - Admin console, Wiki editor, ingestion dashboard, query workspace, evaluation dashboard, and log/trace viewer.


1.  **FastAPI application**
    - Authentication/authorization, REST APIs, validation, orchestration entry points, and application services.


1.  **Wiki service (Agent 2)**
    - Wiki document lifecycle, versioning, indexing, retrieval, and provenance.


1.  **Repository ingestion service**
    - Repository scanning, file filtering, parsing, chunking, embedding generation, and vector-index upsert.


1.  **Vector retrieval service (Agent 1)**
    - Query embedding, similarity search, metadata filtering, and source chunk retrieval.


1.  **RAG orchestration graph**
    - Query normalization, parallel retrieval, result fusion, reranking, context assembly, answer generation, citation construction, and evaluation handoff.


1.  **Evaluation service**
    - Golden-set evaluation and per-query RAGAS evaluation.


1.  **PostgreSQL**
    - Users/roles, Wiki documents and versions, metadata, job records, query records, evaluation datasets/results, audit events, and trace references.


1.  **Redis**
    - Cache, job broker, short-lived coordination, and optional rate limiting.


1.  **Observability**
    - Structured application logs, distributed trace correlation, LLM traces, metrics, and UI log/trace panel.

### 6.2 Query flow

1.  User submits a query in the UI.


1.  API authenticates/authorizes the request and creates a query/run record.


1.  Normalize the query and calculate a stable cache key using the query plus all configuration/version inputs that can affect the result.


1.  Check the result cache. Return a valid cached result when the complete cache key matches.


1.  On a cache miss, execute vector retrieval and Wiki retrieval in parallel where practical.


1.  Normalize and deduplicate retrieved passages; retain source IDs, scores, and provenance.


1.  Fuse retrieval results and rerank the combined candidate set.


1.  Assemble a bounded context with source references and invoke the answer-generation model.


1.  Return the answer, citations, retrieval details, and trace/run identifier.


1.  Persist the query, result, source references, configuration fingerprint, and cache metadata.


1.  Make the completed result eligible for RAGAS evaluation.

The application must not silently reuse a cached answer after relevant source documents, embeddings, retrieval settings, prompts, models, or reranker configuration have changed. These dependencies must be represented in the cache key or cache invalidation/version strategy.

### 6.3 Ingestion flow

1.  Admin configures a repository and ingestion profile.


1.  A background job scans eligible files and excludes configured paths and file types.


1.  Files are parsed and split into chunks using configurable chunking rules.


1.  Each chunk receives stable identifiers and metadata, including repository, path, revision/hash, language, chunk number, and ingestion timestamp.


1.  Embeddings are generated in batches.


1.  Chunks and embeddings are upserted into the configured vector index.


1.  Job status, counts, errors, timings, and trace references are persisted.


1.  A successful run records the repository revision/fingerprint and index namespace/version.

Re-ingestion must be idempotent. Changed chunks should be updated; deleted or excluded files must be handled according to a documented stale-vector cleanup policy. The system must support dry-run/preview before destructive cleanup.

### 6.4 Wiki initialization and update flow

1.  Admin creates a Wiki for a project.


1.  The system creates initial Wiki documents from:
    - `README.md`

    
    - `requirements.spec.md`

    
    - `design.spec.md`


1.  Each document is stored as readable content with metadata, version, source path, content hash, author, timestamps, and status.


1.  Wiki content is parsed/chunked/embedded and indexed for Agent 2 retrieval.


1.  Admin can edit or add documents through the UI/API.


1.  Saving creates a new draft version. Publishing it refreshes the Wiki retrieval index.


1.  The system preserves history and provenance and supports rollback to an earlier version.

The initial three documents are required seed documents. Their exact filenames and paths must be configurable. Missing seed files must produce a clear actionable validation error rather than silently creating empty documents.

## 7. Functional requirements

Priority definitions: **P0** = required for the MVP; **P1** = important follow-on; **P2** = optional enhancement.

### 7.0 Delivery milestones

All P0 requirements remain part of the MVP. They are delivered in two milestones.

**M1: prove the value of the Wiki.** One thin path from ingestion to a measured comparison. A minimal UI or API/CLI is enough, even where a requirement names the UI.

| **Area**      | **M1 requirements**                                  |
|---------------|------------------------------------------------------|
| Configuration | CFG-001 to CFG-006                                   |
| Ingestion     | ING-001 to ING-004, ING-011                          |
| Wiki          | WIKI-001 to WIKI-005, WIKI-007 to WIKI-009, WIKI-011 |
| Query         | RAG-001 to RAG-010, RAG-013, RAG-014                 |
| Evaluation    | EVAL-001 to EVAL-005, EVAL-014                       |
| Jobs          | JOB-001 to JOB-003                                   |
| Observability | OBS-001, OBS-002, OBS-007, OBS-008                   |
| Security      | SEC-001 to SEC-003, backend role authorization       |

M1 limits:

- EVAL-001 needs only file import and dataset versioning.


- Each full re-ingestion writes to a fresh index namespace, so deleted files leave no stale vectors before ING-008 is built.


- Result caching is off, and query runs record cache status `bypass`.

**M2: complete the MVP.** All other P0 requirements, including caching, user-query evaluation, safe stale-vector cleanup, job recovery, and the log/trace UI.

### 7.1 Project and system configuration

- **CFG-001 (P0):** Admin shall configure the local repository root and allowed file extensions.


- **CFG-002 (P0):** Admin shall configure excluded directories/patterns, including VCS metadata, build outputs, dependency folders, secrets, and generated files.


- **CFG-003 (P0):** Admin shall configure embedding model/provider, dimensions where applicable, batch size, and vector index/namespace.


- **CFG-004 (P0):** Admin shall configure retrieval top-k, score thresholds, metadata filters, fusion strategy, reranker, and final context limit.


- **CFG-005 (P0):** Admin shall configure chat model/provider, generation parameters, prompt templates, and timeout/retry policies.


- **CFG-006 (P0):** Configuration changes shall be validated and versioned/fingerprinted so that jobs, queries, and evaluations record the configuration used.


- **CFG-007 (P1):** Provide a configuration export/import mechanism with secrets excluded or separately managed.

### 7.2 Repository ingestion and vector index

- **ING-001 (P0):** Admin shall start a repository ingestion job from the UI and API.


- **ING-002 (P0):** The ingestion pipeline shall scan, parse, chunk, embed, and upsert eligible repository content.


- **ING-003 (P0):** Each indexed chunk shall retain source path, repository identity, revision or content hash, language/file type, chunk identity, and relevant line/offset metadata where available.


- **ING-004 (P0):** Ingestion shall be idempotent and safe to retry.


- **ING-005 (P0):** Admin shall view job status: queued, running, succeeded, partially succeeded, failed, or cancelled.


- **ING-006 (P0):** Job details shall include files scanned/skipped/failed, chunks created/updated/deleted, embeddings generated, duration, and error summaries.


- **ING-007 (P0):** The system shall detect unchanged files/chunks and avoid unnecessary embedding calls.


- **ING-008 (P0):** The system shall provide a dry-run/preview and safe stale-vector cleanup policy.


- **ING-009 (P1):** Support incremental ingestion triggered by repository change detection.


- **ING-010 (P1):** Support configurable maximum file size, parser timeouts, and per-file failure isolation.


- **ING-011 (P0):** Before implementation, the existing RAG system shall be inventoried and each component (parser, chunker, embedder, index, retriever) marked reuse, wrap, or replace. ING-001 to ING-004 apply to the resulting pipeline; working components should not be rebuilt without a recorded reason.

### 7.3 LLM Wiki management

- **WIKI-001 (P0):** Admin shall create a project Wiki.


- **WIKI-002 (P0):** Wiki creation shall seed the three initial documents: README, requirements specification, and design specification.


- **WIKI-003 (P0):** Admin shall list, search, view, create, edit, and archive Wiki documents.


- **WIKI-004 (P0):** Each document shall have a stable ID, title, slug, content, document type, status, version, timestamps, author, content hash, and provenance metadata.


- **WIKI-005 (P0):** Saving an edit shall create a new immutable document version rather than silently overwriting history.


- **WIKI-006 (P0):** Admin shall view version history and restore an earlier version by creating a new current version.


- **WIKI-007 (P0):** Publishing or archiving shall trigger or enqueue re-indexing of affected documents.


- **WIKI-008 (P0):** Wiki retrieval shall return document/version references and relevant passage-level citations.


- **WIKI-009 (P0):** The system shall distinguish curated Wiki content from raw repository chunks in retrieval results and UI.


- **WIKI-010 (P1):** Support document tags, relationships, backlinks, and cross-document references.


- **WIKI-011 (P0):** Document versions shall have draft, published, and archived states. Saving creates a draft; an explicit publish action makes it retrievable and triggers indexing. The previous published version stays retrievable until the new one is indexed. Seed documents are published on creation. A superseded state is P1.


- **WIKI-012 (P1):** Provide conflict detection when two edits are based on the same older version.


- **WIKI-013 (P1):** An LLM may draft new or updated Wiki pages from changed source files. Drafts shall cite their sources and shall not be published without administrator approval.


- **WIKI-014 (P1):** An LLM may propose cross-links between pages for administrator approval.


- **WIKI-015 (P1):** Flag a page as possibly stale when the content hash of a source it was derived from changes.


- **WIKI-016 (P1):** Report contradictions between Wiki pages and repository content for review, without changing either.

### 7.4 RAG query and answer experience

- **RAG-001 (P0):** User shall submit a natural-language query through the UI and API.


- **RAG-002 (P0):** The query graph shall invoke Agent 1 vector retrieval and Agent 2 Wiki retrieval.


- **RAG-003 (P0):** Retrieval branches shall run concurrently where practical and report independent status/timing.


- **RAG-004 (P0):** The system shall combine and deduplicate candidates before reranking.


- **RAG-005 (P0):** The system shall rerank the combined candidates before context assembly.


- **RAG-006 (P0):** The generated answer shall be grounded in retrieved context and include source citations/references.


- **RAG-007 (P0):** The UI shall show the answer, source references, source type (repository or Wiki), and relevant retrieval metadata.


- **RAG-008 (P0):** The system shall handle no-result, low-confidence, model timeout, retrieval failure, and partial-branch failure cases gracefully.


- **RAG-009 (P0):** Each query shall have a unique run ID and correlated trace/log identifiers.


- **RAG-010 (P0):** Persist query, answer, citations, retrieval configuration fingerprint, model identifiers, timings, and cache status.


- **RAG-011 (P1):** Support conversational follow-up with explicit conversation/session context and bounded history.


- **RAG-012 (P1):** Allow users to provide answer feedback (helpful/not helpful and optional reason).


- **RAG-013 (P0):** Retrieval mode shall be configurable as vector-only or hybrid (vector plus Wiki), recorded with each run, and included in the configuration fingerprint.


- **RAG-014 (P0):** Deduplication shall work across repository and Wiki candidates, using source path and content overlap, so a file present in both does not fill the context twice. The Wiki provenance shall be kept on the merged candidate.

### 7.5 Caching and deduplication

- **CACHE-001 (P0):** Redis shall cache completed query results using a deterministic cache key.


- **CACHE-002 (P0):** The key shall include normalized query, relevant user/permission scope, repository/index version, Wiki version/index version, embedding/retrieval/reranker settings, prompt version, and generation model/configuration.


- **CACHE-003 (P0):** Identical requests with the same effective inputs shall reuse the cached result within the configured TTL.


- **CACHE-004 (P0):** Changed source/index/configuration versions shall cause a cache miss or explicit invalidation.


- **CACHE-005 (P0):** Evaluation results shall be deduplicated by query/result identity plus evaluator/model/metric/dataset version and evaluation configuration.


- **CACHE-006 (P0):** Cache records shall distinguish cache hit, miss, bypass, and expired/invalidated states.


- **CACHE-007 (P1):** Admin shall configure TTL and clear selected cache namespaces.


- **CACHE-008 (P1):** Use request coalescing/single-flight behavior to avoid duplicate expensive work for simultaneous identical cache misses.

### 7.6 RAGAS evaluation

#### Admin golden dataset

- **EVAL-001 (P0):** Admin shall create, edit, import, export, version, and deactivate golden evaluation records.


- **EVAL-002 (P0):** A golden record shall support a query, expected/reference answer, and optional reference contexts, source references, tags, and notes.


- **EVAL-003 (P0):** Admin shall run a RAGAS evaluation suite against a selected application/index/Wiki/configuration version.


- **EVAL-004 (P0):** Evaluation reports shall show dataset version, run configuration, metric values, sample-level results, failures, and aggregate scores.


- **EVAL-005 (P0):** Store evaluation runs and results in PostgreSQL for comparison over time.


- **EVAL-006 (P1):** Support baseline comparison and regression thresholds.


- **EVAL-014 (P0):** Run the same golden dataset version in vector-only and hybrid modes, with all other settings equal, and report per-metric and per-sample differences. Proposed pass target, on at least 30 records with reference answers: mean context recall improves by at least 0.05 and mean faithfulness drops by no more than 0.02. Golden reference answers shall never be indexed.

#### User query evaluation

- **EVAL-007 (P0):** A user shall be able to request evaluation of a completed query and its generated answer.


- **EVAL-008 (P0):** Evaluation shall use the actual retrieved contexts and answer from that query run, not silently rerun retrieval with different settings.


- **EVAL-009 (P0):** Use appropriate RAGAS metrics based on available reference data. Reference-dependent metrics shall be marked unavailable/not applicable when no reference exists; do not fabricate references.


- **EVAL-010 (P0):** Display metric names, scores, brief explanations, evaluation status, and limitations.


- **EVAL-011 (P0):** Deduplicate/cached evaluation using the query result identity and evaluator configuration.


- **EVAL-012 (P0):** Record evaluator model, RAGAS version, metric versions/configuration, input context IDs, and evaluation timestamp.


- **EVAL-013 (P1):** Support batch evaluation of selected historical queries.

Candidate metrics may include faithfulness, answer relevancy, context precision, context recall, context relevancy/utilization, and answer correctness where reference answers are available. Final metric selection must be validated against the installed RAGAS version and chosen dataset schema.

### 7.7 Job processing

- **JOB-001 (P0):** Long-running ingestion, embedding, Wiki re-indexing, golden-set evaluation, and user-requested RAGAS evaluation shall execute as background jobs rather than blocking HTTP requests.


- **JOB-002 (P0):** Use Redis-backed queueing for the MVP, with PostgreSQL as the durable source of truth for job records and outcomes.


- **JOB-003 (P0):** API shall return a job ID and status for asynchronous operations.


- **JOB-004 (P0):** UI shall poll or subscribe to job status and show progress where measurable.


- **JOB-005 (P0):** Jobs shall support bounded retries, timeouts, idempotency keys, and structured failure reporting.


- **JOB-006 (P0):** Workers shall be restart-safe; queued/running jobs must be reconciled after process restart.


- **JOB-007 (P1):** Support cancellation for jobs at safe checkpoints.


- **JOB-008 (P1):** Support configurable worker concurrency and queue priorities.

**Decision:** Use a queue. Repository ingestion, embedding, indexing, and RAGAS evaluation can take seconds to minutes, incur provider costs, and need retries/progress reporting. Keep lightweight reads and normal query orchestration synchronous initially if they reliably fit the request timeout; optionally queue query execution later if latency or workload warrants it.

### 7.8 Logs, traces, and observability

- **OBS-001 (P0):** Generate a correlation ID for every UI/API request and propagate it through graph nodes, workers, database operations, and LLM calls where supported.


- **OBS-002 (P0):** Emit structured logs with timestamp, severity, service/component, request ID, run ID, job ID, trace ID, duration, and error details.


- **OBS-003 (P0):** Capture trace spans for query orchestration, both retrieval agents, fusion, reranking, context assembly, generation, evaluation, and background jobs.


- **OBS-004 (P0):** Capture model/provider, model parameters, token usage, latency, retries, and cost where the provider exposes them.


- **OBS-005 (P0):** Provide a UI log/trace panel with filtering by time, severity, request/run/job ID, component, and status.


- **OBS-006 (P0):** Provide a query/run detail view that links the UI action to backend trace and related logs.


- **OBS-007 (P0):** Redact API keys, credentials, and configured sensitive values from logs and traces.


- **OBS-008 (P0):** Do not log full prompts, source files, or user content by default unless explicitly enabled for local debugging; provide configurable redaction and retention.


- **OBS-009 (P1):** Provide dashboards for request latency, retrieval latency, job throughput/failures, cache hit rate, token usage, and evaluation scores.

LangSmith and Langfuse overlap in tracing capabilities. The implementation should define one primary tracing integration for the MVP and a small adapter/interface for optional secondary export. Avoid duplicating traces or adding operational complexity without a clear need.

### 7.9 Security requirements

- **SEC-001 (P0):** Retrieved repository and Wiki text shall be treated as untrusted data. Prompts shall separate it from instructions, it shall not be able to trigger actions or configuration changes, and tests shall include injected instructions.


- **SEC-002 (P0):** Ingestion and Wiki indexing shall scan file content for likely secrets, in addition to path exclusions, and skip or redact matches before embedding. Reports shall not show the values.


- **SEC-003 (P0):** Masking shall be applied before data is exported to LangSmith, Langfuse, or any external tracing service. Full prompt and content capture shall be off by default.

## 8. UI/UX requirements

### 8.1 Visual direction: glassmorphism

Create a clean, technical, modern interface using restrained glassmorphism:

- Layered translucent surfaces with subtle backdrop blur.


- Readable contrast and accessible text sizes; avoid low-contrast frosted text.


- Soft borders, restrained shadows, consistent spacing, and a clear visual hierarchy.


- Dark and light themes if practical; dark theme may be the initial default.


- Use glass effects selectively for navigation, panels, dialogs, and summary cards rather than every surface.


- Provide responsive layouts for desktop and tablet widths.

### 8.2 Main navigation

- Dashboard


- Ask / RAG Workspace


- LLM Wiki


- Repository & Indexing


- Evaluation


- Jobs


- Logs & Traces


- Settings

### 8.3 Admin screens

1.  **Dashboard:** system health, index/Wiki status, recent jobs, recent queries, evaluation summary, cache statistics.


1.  **Repository & Indexing:** repository path, ingestion profile, include/exclude rules, embedding/index settings, dry run, start job, job history.


1.  **LLM Wiki:** document list, search, editor, Markdown preview, metadata, version history, re-index status.


1.  **Golden Dataset:** query/reference-answer editor, optional reference contexts, tags, import/export, dataset versions.


1.  **Evaluation:** choose dataset and configuration, launch evaluation, progress, metric summary, sample-level drill-down, run comparison.


1.  **Logs & Traces:** searchable log table, trace timeline/tree, job/request detail, error inspection.


1.  **Settings:** model/provider configuration, retrieval/reranking settings, cache TTL, job settings, observability settings.

### 8.4 User screens

1.  **RAG Workspace:** query input, answer display, citations, source-type labels, retrieval details, evaluation action.


1.  **Evaluation result:** metric scores, explanations, evaluation provenance, cached/new status.


1.  **History:** prior questions, answers, timestamps, and evaluation status.

### 8.5 UI behavior

- Show loading, empty, success, partial-success, and error states.


- Confirm destructive actions.


- Use optimistic UI only where rollback/error handling is clear.


- Provide Markdown rendering with safe sanitization.


- Keep long-running work visible through job status/progress.


- Ensure all important actions are keyboard accessible.

## 9. API requirements

Expose versioned REST endpoints under `/api/v1`. Exact schemas should be finalized during design; representative endpoint groups follow.

| **Method** | **Endpoint**                                    | **Role**     | **Purpose**                    |
|------------|-------------------------------------------------|--------------|--------------------------------|
| GET        | `/health`                                       | Public/local | Health/readiness               |
| GET/PUT    | `/api/v1/settings`                              | Admin        | Read/update validated settings |
| POST       | `/api/v1/ingestion/jobs`                        | Admin        | Start ingestion                |
| GET        | `/api/v1/ingestion/jobs`                        | Admin        | List ingestion jobs            |
| GET        | `/api/v1/jobs/{job_id}`                         | Authorized   | Job status/details             |
| POST       | `/api/v1/wiki`                                  | Admin        | Create Wiki                    |
| GET        | `/api/v1/wiki/documents`                        | Authorized   | List/search documents          |
| POST       | `/api/v1/wiki/documents`                        | Admin        | Create document                |
| GET        | `/api/v1/wiki/documents/{id}`                   | Authorized   | Read document                  |
| PUT        | `/api/v1/wiki/documents/{id}`                   | Admin        | Create new document version    |
| GET        | `/api/v1/wiki/documents/{id}/versions`          | Admin        | Version history                |
| POST       | `/api/v1/wiki/documents/{id}/publish/{version}` | Admin        | Publish version                |
| POST       | `/api/v1/wiki/documents/{id}/archive`           | Admin        | Archive document               |
| POST       | `/api/v1/wiki/documents/{id}/restore/{version}` | Admin        | Restore version                |
| POST       | `/api/v1/wiki/reindex`                          | Admin        | Queue Wiki indexing            |
| POST       | `/api/v1/query`                                 | User         | Execute RAG query              |
| GET        | `/api/v1/query/{run_id}`                        | Authorized   | Retrieve query result/details  |
| POST       | `/api/v1/evaluations/golden-datasets`           | Admin        | Create dataset                 |
| GET/PUT    | `/api/v1/evaluations/golden-datasets/{id}`      | Admin        | Read/update dataset            |
| POST       | `/api/v1/evaluations/golden-datasets/{id}/runs` | Admin        | Queue golden-set evaluation    |
| POST       | `/api/v1/query/{run_id}/evaluate`               | User         | Queue user-query evaluation    |
| GET        | `/api/v1/evaluations/{evaluation_id}`           | Authorized   | Evaluation status/result       |
| GET        | `/api/v1/observability/logs`                    | Admin        | Search structured logs         |
| GET        | `/api/v1/observability/traces/{trace_id}`       | Authorized   | Trace detail                   |

API requirements:

- Use Pydantic request/response schemas and consistent error envelopes.


- Validate role and resource permissions on every protected endpoint.


- Support pagination, filtering, and sorting for list endpoints.


- Use idempotency keys for job-creating endpoints.


- Return `202 Accepted` with a job/evaluation ID for queued work.


- Apply request-size limits, timeouts, and safe error messages.


- Provide OpenAPI documentation through FastAPI.


- Never return secrets in settings responses.

## 10. Data and persistence requirements

PostgreSQL is the source of truth for application metadata and durable records. Redis is a cache/queue/coordination layer, not the only store for important business data.

Core entities/tables should include:

- `users`, `roles`, `user_roles` (or a simpler local role model for MVP)


- `projects`, `project_settings`, `configuration_versions`


- `repositories`, `ingestion_profiles`, `ingestion_jobs`, `ingestion_job_events`


- `wiki_spaces`, `wiki_documents`, `wiki_document_versions`, `wiki_index_records`


- `query_runs`, `query_sources`, `query_feedback`


- `golden_datasets`, `golden_dataset_versions`, `golden_dataset_items`


- `evaluation_runs`, `evaluation_results`, `evaluation_item_results`


- `background_jobs` or a durable job metadata table


- `audit_events`


- `trace_references` and/or structured log metadata, depending on observability storage

Use foreign keys, indexes, uniqueness constraints, created/updated timestamps, and explicit status fields. Store large source content and vector payloads in the most appropriate store; avoid duplicating large blobs in PostgreSQL without a reason. Persist references and hashes so records remain traceable to their source.

## 11. OOAD and code-structure requirements

Use separation of concerns, dependency inversion, and explicit domain boundaries. Keep framework code at the edges.

Suggested backend domains/modules:

- `identity`: users, roles, authorization


- `projects`: project and configuration management


- `ingestion`: repository scanning, parsing, chunking, embedding, upsert


- `wiki`: documents, versions, indexing, retrieval


- `retrieval`: vector and Wiki retrievers, fusion, deduplication, reranking


- `rag`: LangGraph workflow and answer generation


- `evaluation`: RAGAS datasets, execution, metrics, reports


- `jobs`: queue abstraction, workers, retry policy


- `observability`: logging, tracing, metrics, redaction


- `shared`: settings, errors, IDs, interfaces, utilities

Key design expectations:

- Define interfaces/ports for vector stores, embedding providers, LLM providers, rerankers, job queues, caches, and tracing exporters.


- Use dependency injection; business services should not instantiate infrastructure clients directly.


- Keep domain models separate from ORM and API schemas.


- Use typed request/response contracts and explicit service boundaries.


- Model the LangGraph workflow as named, testable nodes with typed state.


- Keep agents focused: Agent 1 retrieves vector-indexed repository content; Agent 2 retrieves curated Wiki knowledge. Neither should own UI or persistence concerns.


- Avoid unnecessary microservices for a localhost MVP. Start with a modular monolith plus separate worker process(es).

Suggested frontend structure:

- `app/` for Next.js routes/layouts


- `features/` for Wiki, ingestion, query, evaluation, jobs, and observability


- `components/` for reusable UI components


- `lib/api/` for typed API clients


- `lib/auth/` for role/session handling


- `lib/types/` for shared frontend contracts


- `styles/` for design tokens and glassmorphism styles

## 12. Non-functional requirements

### 12.1 Security and privacy

- Bind application services to loopback/localhost by default; do not expose publicly by default.


- Keep secrets in environment variables or a local secret mechanism; never commit them.


- Exclude likely secret files and sensitive paths from repository ingestion by default.


- Redact credentials and sensitive data from logs/traces.


- Enforce backend role authorization.


- Sanitize Markdown/HTML rendering and validate uploaded/imported files.


- Provide safe local CORS configuration and CSRF protections where cookie-based authentication is used.

### 12.2 Reliability and recovery

- Make ingestion and evaluation jobs retryable and idempotent.


- Persist job state and reconcile interrupted jobs after restart.


- Handle partial failures in retrieval branches without losing the entire query where a safe fallback exists.


- Provide database migrations and backup/export guidance for important Wiki and evaluation data.

### 12.3 Performance

- Run vector and Wiki retrieval concurrently where practical.


- Batch embedding operations.


- Avoid re-embedding unchanged content.


- Cache expensive query and evaluation results with complete dependency-aware keys.


- Paginate large tables and histories.


- Record performance timings before optimizing; no unsupported hard real-time latency promise is imposed in this MVP.

### 12.4 Maintainability and quality

- Use type checking, linting, formatting, migrations, and automated tests.


- Keep configuration external to code.


- Pin and document compatible dependency versions.


- Provide useful local setup instructions and sample environment configuration.


- Include structured errors and actionable diagnostics.

### 12.5 Local-only operation

- Frontend and backend should bind to `127.0.0.1` by default.


- External model/API calls may be used if configured, but the application UI/API itself must not be publicly exposed.


- Document which data leaves the machine when external LLM, embedding, tracing, or evaluation providers are enabled.


- Provide a local/offline-compatible option where the selected model and vector database support it.

## 13. Testing requirements

- **Unit tests:** chunking, stable IDs, hashing, cache-key generation, versioning, fusion, deduplication, authorization, and evaluation mapping.


- **Integration tests:** PostgreSQL repositories, Redis cache/queue, vector DB adapter, embedding adapter, Wiki indexing/retrieval, and job restart behavior.


- **API tests:** role permissions, validation, pagination, idempotency, error responses, and job lifecycle.


- **End-to-end tests:** admin creates Wiki and ingests repository; user asks a question; answer includes sources; user evaluates result; admin runs golden-set evaluation.


- **RAG quality tests:** fixed golden dataset, metric thresholds, and regression comparisons.


- **Failure tests:** provider timeout, vector DB unavailable, Redis unavailable, malformed source file, partial retrieval failure, worker restart, and duplicate requests.


- **UI tests:** core navigation, Wiki editing/versioning, query workflow, job progress, evaluation display, and log filtering.

## 14. Acceptance criteria for MVP

The MVP is acceptable when all of the following are demonstrated locally:

1.  Admin can configure a repository and successfully run an idempotent ingestion job.


1.  Eligible repository chunks are embedded and upserted into the configured vector index with traceable metadata.


1.  Admin can create a Wiki seeded from README, requirements spec, and design spec.


1.  Admin can create/edit/archive Wiki documents and inspect version history.


1.  Publishing a Wiki version triggers indexing so Agent 2 retrieves it; unpublished drafts are never retrieved.


1.  A user query invokes both Agent 1 and Agent 2, combines their results, reranks candidates, and generates a cited answer.


1.  The UI identifies whether each source came from the repository index or Wiki.


1.  Repeating an identical query with unchanged effective inputs can return a cache hit; changing a relevant source/configuration version prevents stale reuse.


1.  Admin can maintain a golden query/reference dataset and run a RAGAS evaluation.


1.  A user can request RAGAS evaluation of a completed query result using that run’s actual answer and retrieved contexts.


1.  Duplicate evaluation requests with identical inputs/configuration reuse a valid prior result.


1.  Long-running ingestion and evaluation operations run as background jobs with visible status and useful failure details.


1.  UI/API/worker/LLM activity can be correlated through request, run, job, and trace IDs and inspected in the log/trace UI.


1.  Secrets are not exposed in API responses, logs, or traces.


1.  Automated tests cover the critical workflows and failure paths.


1.  A golden-set report compares vector-only with hybrid retrieval and states whether the EVAL-014 target was met.


1.  Tests show that injected instructions in retrieved text are not acted on and that planted test secrets are neither indexed nor exported.

M1 is accepted when criteria 1, 2, 3, 5, 6, 7, 16, and 17 are demonstrated. The MVP is accepted when all criteria are demonstrated.

## 15. Key implementation decisions

| **Topic**        | **MVP decision**                                              | **Rationale**                                                   |
|------------------|---------------------------------------------------------------|-----------------------------------------------------------------|
| Architecture     | Modular monolith + worker                                     | Clear OOAD boundaries without premature microservices           |
| Retrieval        | Parallel vector and Wiki retrieval                            | Combines raw code knowledge and curated project knowledge       |
| Ranking          | Candidate fusion, deduplication, then reranking               | Gives the reranker a unified candidate set                      |
| Jobs             | Redis-backed background queue; PostgreSQL durable job records | Ingestion/evaluation are long-running and need retries/progress |
| Cache            | Redis with dependency-aware versioned keys                    | Prevents stale answers and duplicate work                       |
| Wiki history     | Immutable versions                                            | Auditable edits and reliable rollback                           |
| Evaluation       | Admin golden-set + user per-query evaluation                  | Supports regression measurement and practical feedback          |
| Tracing          | One primary tracing platform initially; adapter for another   | Avoids duplicate instrumentation and operational overhead       |
| Local deployment | Localhost-only app, Docker Compose for dependencies           | Simple repeatable developer setup                               |

## 16. Open questions for the design specification

These are deliberate design decisions to resolve before implementation; they do not block this requirements baseline.

1.  Which vector database and existing index are already in use, and what are their metadata/filtering capabilities?


1.  Which embedding, chat, and reranking models/providers should be supported first?


1.  Should the Wiki index use the same vector database with a separate collection/namespace, or a separate store?


1.  Which Redis-backed job framework will be selected (for example, RQ, Celery, or ARQ), based on async requirements and operational simplicity?


1.  Which tracing platform is primary for the MVP: LangSmith or Langfuse? What data should be exported to the other, if any?


1.  Which authentication mechanism is sufficient for a single-user localhost MVP?


1.  Resolved in 1.1: Wiki edits require an explicit publish action (WIKI-011).


1.  What is the expected repository size and maximum source-file size?


1.  Which RAGAS metrics and thresholds are appropriate for the first golden dataset?


1.  Should user-query evaluation be automatic, user-triggered, or configurable? The MVP baseline is user-triggered to control cost.


1.  Which parts of the existing RAG system will be reused (ING-011)?


1.  Is LLM-assisted Wiki maintenance (WIKI-013 to WIKI-016) needed in the MVP, or can it follow?


1.  Is the EVAL-014 pass target appropriate once baseline scores are known?

## 17. Assumptions

- An existing vector DB RAG implementation or at least a usable vector database/index is available to integrate with.


- The initial project Wiki is seeded from three local Markdown files.


- The application is for local development and evaluation, initially operated by a small number of trusted users.


- LLM, embedding, reranking, LangSmith/Langfuse, and RAGAS model-judge calls may incur external API costs unless local models are configured.


- The exact RAGAS metric API and supported integrations depend on the pinned RAGAS release.


- The UI should make the system’s evidence and execution path inspectable, but should not expose secrets or unrestricted internal chain-of-thought.

**End of requirements specification.**


