# Requirements Specification — LLM Wiki + Hybrid RAG

| | |
|---|---|
| Document | REQ_LLMWiki_vecdb_RAG — clean consolidated edition |
| Version | 2.0 (supersedes requirements spec 1.1 in `docs/requirements.md`) |
| Date | 13 December 2026 |
| Status | Reflects what was specified **and** what the build delivered; the Status column says which requirements are met, unverified or open |
| Deployment | Localhost only (`127.0.0.1`) |
| Companions | `docs/design.md` (how), `docs/designing_tests.md` (proof), `docs/UNVERIFIED.md` (what has not run against a real service) |

This edition keeps every requirement ID of spec 1.1 and applies the decisions the design made on top of it: the Wiki is **self-building** (written by an LLM, approved by a person), `wiki_audit` and Wiki upkeep are in scope, and one tracing path (built-in panel) is primary. Where this file and the design disagree, the design wins.

**Status legend.** ✅ built and tested offline with fake providers · ⚠️ built, tested offline, **never run against the real service** (see `docs/UNVERIFIED.md`) · ◻ not built.

---

## 1. Purpose

Answer questions about a code repository with cited evidence from two sources, and **measure** whether the second source helps:

1. **Agent 1 — repository search:** dense (vector) plus keyword retrieval over an indexed code repository.
2. **Agent 2 — LLM Wiki:** curated, versioned project knowledge. Pages are drafted by an LLM from the repository, checked by rules, and published only after an administrator approves.

The application combines, reranks and cites the evidence, exposes how every answer was built, and reports vector-only vs hybrid quality on a fixed golden dataset.

## 2. Goals and non-goals

**Goals**
- G1 Cited answers from two agents. G2 Prove or disprove that the Wiki improves retrieval (EVAL-014). G3 Make every answer explainable (retrieved, in context, dropped, why). G4 Keep the code readable (ports and adapters, typed contracts, documented context decisions). G5 Run on one 8 GB laptop.

**Anti-goals (failures even if the software "works")**
- A comparison that favours the Wiki because the two modes were configured unequally.
- A context window assembled by code nobody can explain.
- An answer that cannot be traced to passages.
- Draft Wiki text reaching an answer; a generated page published without approval.
- A secret reaching an embedding provider, a log or a trace.

**Non-goals:** cloud deployment, multi-tenancy, high availability, Kubernetes, model training, automatic rewriting of repositories, guaranteeing factual correctness (the system exposes evidence and measures quality instead).

## 3. Users and roles

| Role | Can |
|---|---|
| `admin` | Configure repositories, settings and prompts; run ingestion; create, edit, approve and archive Wiki pages; run the Wiki builder and lint; manage golden datasets; run comparisons; see logs, traces, jobs |
| `user` | Ask questions; read live Wiki pages; see stages and context summary of own runs; evaluate own answers; save an answer as a Wiki *draft*; view own history |

Authorization is enforced in the backend on every endpoint; hiding a control is not authorization. Local login with server-side session cookie and CSRF token.

## 4. Scope and delivery

M1 proves the Wiki's value on one thin path; M2 completes the MVP. M1 is accepted when acceptance criteria 1, 2, 3, 5, 6, 7, 16 and 17 are demonstrated; the MVP when all 17 are.

## 5. Functional requirements

Priorities: **P0** required for the MVP, **P1** follow-on.

### 5.1 Configuration

| ID | Requirement | P | Status |
|---|---|---|---|
| CFG-001 | Admin configures repository root and allowed file extensions | P0 | ✅ |
| CFG-002 | Admin configures excluded directories and patterns (VCS, builds, dependencies, secrets, generated files) | P0 | ✅ |
| CFG-003 | Admin configures embedding model, dimension, batch size, index/namespace. A change to model or dimension is saved as a **pending** configuration | P0 | ⚠️ pending config saved; the rebuild job that applies it is ◻ |
| CFG-004 | Admin configures top-k, thresholds, filters, fusion, reranker and context limits | P0 | ✅ |
| CFG-005 | Admin configures chat model, parameters, prompt templates (the grounding and untrusted-data preamble is fixed and not editable), timeouts and retries | P0 | ✅ |
| CFG-006 | Configuration is validated and fingerprinted; runs, jobs and evaluations record the fingerprint used | P0 | ✅ |
| CFG-007 | Configuration export/import without secrets | P1 | ◻ |

### 5.2 Repository ingestion

| ID | Requirement | P | Status |
|---|---|---|---|
| ING-001 | Admin starts ingestion from UI and API | P0 | ✅ |
| ING-002 | Pipeline scans, parses, chunks, embeds and upserts eligible content | P0 | ⚠️ embeddings/vector store are fakes in tests |
| ING-003 | Every chunk keeps path, repository, content hash, language, chunk id and line range | P0 | ✅ |
| ING-004 | Ingestion is idempotent and safe to retry: deterministic chunk ids, every full run writes to a **new** namespace, the active pointer moves only after verification | P0 | ✅ |
| ING-005 | Job status: queued, running, succeeded, partially succeeded, failed, cancelled | P0 | ✅ |
| ING-006 | Job details: files scanned/skipped/failed, chunks added/changed/removed, embeddings, duration, error summaries | P0 | ✅ |
| ING-007 | Unchanged files/chunks cause no embedding call (cache by content hash, model, dimension) | P0 | ✅ |
| ING-008 | Dry run and safe stale-vector cleanup (keeps the rollback version and anything runs or evaluations refer to; deleting needs `dry_run=false` and `confirm=true`) | P0 | ✅ |
| ING-009 | Incremental ingestion triggered by change detection | P1 | ◻ |
| ING-010 | Maximum file size, per-file failure isolation | P1 | ✅ (parser timeouts ◻) |
| ING-011 | Existing RAG system inventoried; each component marked reuse/wrap/replace | P0 | ✅ (design §2.1: build fresh, port lessons) |

### 5.3 LLM Wiki

| ID | Requirement | P | Status |
|---|---|---|---|
| WIKI-001 | Admin creates a project Wiki | P0 | ✅ |
| WIKI-002 | Creation seeds README, requirements spec and design spec from configurable paths; a missing file is a validation error and nothing is created | P0 | ✅ |
| WIKI-003 | List, search, view, create, edit, archive pages | P0 | ✅ |
| WIKI-004 | Page has stable id, title, slug, content, type, status, version, timestamps, author, content hash, provenance | P0 | ✅ |
| WIKI-005 | Saving an edit creates a new immutable version (database trigger enforces immutability) | P0 | ✅ |
| WIKI-006 | Version history; restore copies an old version into a new draft | P0 | ✅ |
| WIKI-007 | Publish or archive triggers re-indexing | P0 | ✅ |
| WIKI-008 | Wiki retrieval returns document/version references and passage-level citations | P0 | ✅ |
| WIKI-009 | Curated Wiki content is distinguished from raw repository chunks in retrieval and UI | P0 | ✅ |
| WIKI-010 | Links `[[slug]]`, backlinks, cross-references (document tags) | P1 | ✅ links and backlinks · tags ◻ |
| WIKI-011 | Version states draft/published/archived. Publish is two-phase: mark published and queue indexing; the previous version stays retrievable until the new one is indexed. Only the version a document's `indexed_version_id` points to is ever retrieved | P0 | ✅ |
| WIKI-012 | Edit-conflict detection (`base_version` mismatch → 409) | P1 | ✅ |
| WIKI-013 | LLM drafts pages from source files: plan → cost estimate → plan check → one call per page → verification → review queue → approval | P1 (in scope) | ✅ |
| WIKI-014 | Cross-links proposed by the builder are reviewed with the draft | P1 | ✅ |
| WIKI-015 | A page is flagged stale when a source's content hash changes or the file disappears; a refresh plan waits for approval | P1 | ✅ |
| WIKI-016 | Lint reports broken links, orphans, stale pages (free) and contradictions with sources and missing topics (model, capped at US$1 per run); each finding says what was checked (`rule_check`, `checked_against_source`, `not_checked`); lint changes nothing | P1 | ✅ |
| WIKI-017 | `wiki_audit`: one append-only row per Wiki operation, written in the same transaction as the change, never containing page text or secrets | P0 (added by design) | ✅ |

### 5.4 Query and answer

| ID | Requirement | P | Status |
|---|---|---|---|
| RAG-001 | Natural-language query through UI and API (streamed over SSE or JSON) | P0 | ✅ |
| RAG-002 | The query graph invokes Agent 1 and Agent 2 | P0 | ✅ |
| RAG-003 | Branches run concurrently and report independent status and timing; each catches its own errors and timeout | P0 | ✅ |
| RAG-004 | Candidates are combined and deduplicated before reranking, across sources, keeping Wiki provenance on the survivor | P0 | ✅ |
| RAG-005 | The union of both pools is reranked with no shared cut-off | P0 | ⚠️ real reranker unverified; lexical fallback tested |
| RAG-006 | Answers are grounded in retrieved context with citations (`search_result` blocks, citations enabled) | P0 | ⚠️ real model format unverified |
| RAG-007 | UI shows answer, sources, source type (Repository / Wiki) and retrieval metadata | P0 | ✅ code · browser not exercised |
| RAG-008 | Graceful handling of no result, low confidence, model timeout, retrieval failure, partial failure (degradation table in design §7.3) | P0 | ✅ |
| RAG-009 | Each query has a run id correlated with trace and log ids | P0 | ✅ |
| RAG-010 | Persist query, answer, citations, configuration fingerprint, model ids, timings, cache status | P0 | ✅ |
| RAG-011 | Conversation follow-up with bounded history: newest turns verbatim, older turns summarised, earlier evidence never resent, follow-ups rewritten to stand alone | P1 | ✅ |
| RAG-012 | Feedback helpful / not helpful with optional reason | P1 | ✅ API · no UI button |
| RAG-013 | Retrieval mode `vector_only` or `hybrid`, recorded with each run and in the configuration fingerprint. In `vector_only` Agent 2 is not invoked at all | P0 | ✅ |
| RAG-014 | Cross-source dedup by path and content overlap | P0 | ✅ |
| RAG-015 | Context engineering: every technique has a CE-id, appears in a `CONTEXT-ENG:` code block, in `docs/context-register.md`, in traces and in the manifest; the model sees only what was selected within a stated budget (default evidence 8,000 tokens, ≤ 3 chunks per source) | P0 (added by design) | ✅ |
| RAG-016 | Wiki retrieval extras: contents-list page pick, one-hop link expansion, citation follow, each capped, each switchable, each marked on the candidate (`via`) | P0 (added by design) | ✅ |
| RAG-017 | Repository wins over a Wiki page when they disagree, and the answer says so | P0 (added by design) | ⚠️ stated in the prompt; behaviour needs a real model |

### 5.5 Caching

| ID | Requirement | P | Status |
|---|---|---|---|
| CACHE-001 | Completed results cached with a deterministic key | P0 | ✅ |
| CACHE-002 | Key = normalised query, history hash, role scope, retrieval mode, lexical switch, index version, Wiki revision, configuration fingerprint, prompt version, model, effort | P0 | ✅ |
| CACHE-003 | Identical inputs within the TTL reuse the result | P0 | ✅ |
| CACHE-004 | Changed source, index or configuration version misses; stale answers are never served | P0 | ✅ |
| CACHE-005 | Evaluation results deduplicated by result hash, judge model, evaluator version, metric set, config, dataset version | P0 | ✅ |
| CACHE-006 | Cache state recorded per run: hit, miss, bypass, expired, invalidated | P0 | ✅ |
| CACHE-007 | Configurable TTL and cache clearing | P1 | ✅ TTL setting, clear all · per-namespace ◻ |
| CACHE-008 | Single-flight for simultaneous identical misses | P1 | ⚠️ Redis lock unverified |
| — | Default: **off** (runs record `bypass`); degraded, partial and abstained answers are never cached | P0 | ✅ |

### 5.6 Evaluation

| ID | Requirement | P | Status |
|---|---|---|---|
| EVAL-001 | Golden records: create, edit, import, export, version, deactivate; JSON Lines format with a validator that reports line numbers | P0 | ✅ |
| EVAL-002 | Record has question, reference answer, reference sources (file + symbol/heading), category, tags, author, date, notes | P0 | ✅ |
| EVAL-003 | Run a suite against a selected index and Wiki snapshot | P0 | ✅ |
| EVAL-004 | Report shows dataset version, configuration, metrics, per-sample results, failures, aggregates | P0 | ✅ |
| EVAL-005 | Runs and results stored in PostgreSQL | P0 | ✅ |
| EVAL-006 | Baseline comparison and regression thresholds | P1 | ✅ deliberate baseline promotion · automated thresholds ◻ |
| EVAL-007 | A user requests evaluation of a completed query | P0 | ✅ |
| EVAL-008 | Evaluation uses the stored answer and stored contexts; never re-retrieves | P0 | ✅ |
| EVAL-009 | Reference-dependent metrics are *not applicable* when no reference exists; never invented | P0 | ✅ |
| EVAL-010 | Show metric names, scores, brief explanation (labelled judge commentary), status, limitations | P0 | ✅ |
| EVAL-011 | Identical requests reuse the prior result | P0 | ✅ |
| EVAL-012 | Record evaluator model, version, metric configuration, context ids, timestamp | P0 | ✅ |
| EVAL-013 | Batch evaluation of historical queries | P1 | ◻ |
| EVAL-014 | Same dataset version in `vector_only` and `hybrid`, all else equal, with a **pinned Wiki snapshot** and index. Report per-metric and per-sample differences with a bootstrap 95% interval. Pass target (≥ 30 records with references): mean context recall +0.05 or more with the interval above 0, and faithfulness not lower than −0.02 (interval entirely above); otherwise fail or inconclusive. More abstentions in hybrid block a pass. Degraded pairs are retried twice, then excluded and listed. Golden reference answers are never indexed or written into the Wiki | P0 | ✅ machinery · ⚠️ real scores need a real judge |

Metrics: faithfulness, answer relevancy, context precision, context recall, answer correctness (judge-based) plus deterministic recall@k and MRR. Judge: a different, stronger model than the generator.

### 5.7 Jobs

| ID | Requirement | P | Status |
|---|---|---|---|
| JOB-001 | Ingestion, embedding, Wiki indexing and writing, evaluation and lint run as background jobs | P0 | ✅ |
| JOB-002 | Redis-backed queue; PostgreSQL is the durable record (row first, then enqueue) | P0 | ⚠️ SAQ/Redis adapter unverified; in-memory queue tested |
| JOB-003 | API returns a job id and status (`202`) | P0 | ✅ |
| JOB-004 | UI polls job status and shows progress | P0 | ✅ code |
| JOB-005 | Bounded retries (transient errors only), timeouts, idempotency keys, structured failures | P0 | ✅ |
| JOB-006 | Restart-safe: lost queued jobs re-enqueued, expired heartbeats recovered | P0 | ✅ (`SKIP LOCKED` on PostgreSQL unverified) |
| JOB-007 | Cancellation at safe checkpoints | P1 | ✅ |
| JOB-008 | Configurable concurrency and queue priorities | P1 | ◻ |

### 5.8 Observability

| ID | Requirement | P | Status |
|---|---|---|---|
| OBS-001 | Request id on every request, propagated through graph nodes, jobs (payload) and provider calls; W3C `traceparent` accepted | P0 | ✅ |
| OBS-002 | Structured JSON logs with time, severity, component, ids, duration, error | P0 | ✅ |
| OBS-003 | Spans for graph nodes, both agents, rerank, generation, jobs | P0 | ✅ |
| OBS-004 | Model spans record model, effort, token counts (input, output, thinking, cache), retries, estimated cost | P0 | ✅ (cache tokens need a real provider) |
| OBS-005 | UI log/trace panel with filters by time, severity, component, ids; users see only their own run's stages | P0 | ✅ code |
| OBS-006 | Run detail links the UI action to its trace and logs; Context Inspector (budget bar, included/dropped with reasons) | P0 | ✅ |
| OBS-007 | One redactor before every sink removes keys, credentials and configured secret values | P0 | ✅ |
| OBS-008 | Prompts, source text and answers are not logged by default; a time-limited debug switch with a banner enables capture; retention logs 7 days, spans 30 days | P0 | ✅ |
| OBS-009 | Health cards: p50/p95 latency, tokens and cost, cache hit rate, job failures, evaluation trend | P1 | ✅ cards · charts ◻ |
| — | The optional external trace viewer (Langfuse) is **not** run on the demo laptop; the `TraceExporter` port exists for it | — | ◻ by design |

### 5.9 Security

| ID | Requirement | P | Status |
|---|---|---|---|
| SEC-001 | Retrieved repository and Wiki text is untrusted data: kept in `search_result` blocks, never in the system prompt; the answer path has no tools; Markdown output is sanitised (no remote images or scripts); tests plant instructions in both a repository file and a Wiki page | P0 | ✅ placement · ⚠️ real-model behaviour |
| SEC-002 | Content is scanned for secrets at ingestion and Wiki indexing; matches are redacted or the chunk is dropped; reports give rule and line, never the value | P0 | ✅ |
| SEC-003 | Masking happens before any export to a tracing service; full prompt capture is off by default | P0 | ✅ |
| SEC-004 | Argon2id passwords, HttpOnly SameSite=Strict session cookie, CSRF token on state-changing calls, strict CORS, security headers, 5 MiB request limit | P0 (added) | ✅ |
| SEC-005 | Every endpoint is tested as anonymous, user, other user and admin | P0 (added) | ✅ |

## 6. Data and persistence

PostgreSQL is the source of truth; Redis (cache, queue, locks) can be wiped without losing business data; the vector store holds vectors, ids and filter metadata only — **no chunk text**. Groups: identity; configuration; repository (index versions, files, chunks, embedding cache); Wiki (spaces, documents, versions, links, page sources, builds, lint findings, `wiki_audit`); jobs; query (conversations, runs, sources, manifests, feedback, cache entries); evaluation (datasets, versions, items, runs, results); observability (logs, spans, audit). Migrations via Alembic; immutability of Wiki versions, golden versions in use, and `wiki_audit` is enforced by database triggers.

## 7. API

Versioned under `/api/v1`, Pydantic schemas, one error envelope `{code, message, request_id, details}`, pagination and filters on lists, `Idempotency-Key` on job creation, `202` for queued work, OpenAPI published at `/api/docs`. `GET /health` (liveness) and `/health/ready` (dependencies) sit outside the prefix. Endpoint groups: auth, settings, repositories and ingestion, jobs, Wiki (documents, versions, builder, drafts, lint, audit, links), query (SSE or JSON, runs, context manifest, feedback, conversations, save-to-wiki, evaluate), evaluations (datasets, comparisons, runs, baseline), observability (logs, traces, runs, metrics, live events, debug), dashboard, cache clear, index cleanup and rollback.

## 8. User interface

Restrained glassmorphism: dark theme default, glass only on navigation, panels, dialogs and cards; tables, code, logs and the editor use solid surfaces; solid fallbacks for `prefers-reduced-transparency` and missing `backdrop-filter`; reduced motion honoured; source type shown by label and icon as well as colour; loading, empty, success, partial and error states; destructive actions confirmed; keyboard access. Screens: Dashboard, Ask (with Context Inspector), LLM Wiki, Wiki builder and review, Wiki Activity, Repository & Indexing, Evaluation, Jobs, Logs & Traces, Settings, History. **Status:** all screens compile and build; none has been exercised in a browser.

## 9. Non-functional requirements

| Area | Requirement |
|---|---|
| Local only | All services bind to `127.0.0.1`; model, embedding and vector calls leave the machine and are documented (design §14.3) |
| Hardware | One laptop with 8 GB: only PostgreSQL and Redis in Docker with memory limits; no local models; no self-hosted Langfuse |
| Code | Python 3.12+, FastAPI, Pydantic v2, SQLAlchemy 2 (async), Alembic, LangGraph, SAQ; Next.js with strict TypeScript; full type hints; ports and adapters; an automated test enforces the dependency direction |
| Reliability | Idempotent, retryable jobs; migrations; degraded answers marked and never cached |
| Testing | Free offline suite with fake adapters (`bash check.sh`: ruff, pyright, pytest, tsc). Real-provider checks are on demand because they cost money |
| Cost control | Estimate shown before indexing, Wiki build, evaluation and model lint; model lint capped at US$1 per run |
| Maintainability | Pinned versions (`docs/versions.md`); every context-engineering function documented with a `CONTEXT-ENG:` block; `docs/context-register.md` kept in step by tests |

## 10. Acceptance criteria

| # | Criterion | Demonstrated |
|---|---|---|
| 1 | Admin configures a repository and runs an idempotent ingestion | ✅ offline |
| 2 | Chunks are embedded and upserted with traceable metadata | ✅ offline · real vector store ⚠️ |
| 3 | Wiki created and seeded from README, requirements and design | ✅ |
| 4 | Create/edit/archive pages, inspect version history | ✅ |
| 5 | Publishing triggers indexing; drafts are never retrieved | ✅ |
| 6 | A query invokes both agents, combines, reranks and generates a cited answer | ✅ offline · real model ⚠️ |
| 7 | UI identifies Repository vs Wiki sources | ✅ code · browser ⚠️ |
| 8 | Identical query can hit the cache; changed inputs miss | ✅ |
| 9 | Admin maintains a golden dataset and runs an evaluation | ✅ |
| 10 | A user evaluates a completed query using its stored answer and contexts | ✅ |
| 11 | Duplicate evaluation requests reuse the prior result | ✅ |
| 12 | Long operations run as background jobs with visible status | ✅ |
| 13 | UI/API/worker/model activity correlates by request, run, job and trace id | ✅ |
| 14 | Secrets appear in no response, log or trace | ✅ (marker-secret test) |
| 15 | Tests cover critical workflows and failure paths | ✅ 146 offline tests |
| 16 | A golden-set report compares vector-only with hybrid and states whether the EVAL-014 target was met | ✅ machinery · scores from fake judge |
| 17 | Injected instructions are not acted on; planted secrets are neither indexed nor exported | ✅ placement and redaction · ⚠️ real-model behaviour |

## 11. Assumptions and open points

- Models: Claude Sonnet 5.5 (answers, Wiki writing, lint), Claude Opus 5.5 (judge), Claude Haiku 5.5 (rewrite, summaries, page picks), Voyage `voyage-code-4` (1024-d embeddings) and `rerank-3`, Pinecone (new index, namespace per corpus version). Identifiers, request shapes and prices must be re-checked against current provider documentation before first use.
- The seed documents usually also sit in the repository, so gains should come mainly from generated pages; write golden records before editing the Wiki toward them, and date both.
- Open: the embedding-rebuild job (CFG-003), the PostgreSQL full-text keyword adapter, true token streaming, prompt caching, UI/E2E tests, and the owner's content work (30+ golden records, review of generated pages).
