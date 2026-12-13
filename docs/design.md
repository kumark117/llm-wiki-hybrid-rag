# Appendix A — Design specification 2.0

| | |
|---|---|
| Document ID | DES_LLMWiki_vecdb_RAG |
| Version | **2.0**, baseline for implementation |
| Date | 13 December 2026 |
| Implements | REQ_LLMWiki_vecdb_RAG.Spec v1.1 |
| Deployment | Localhost only |
| Companions | `designing_tests.md`, `Arch_Diagrams.pdf`, `Arch-agentic.docx`, `workflow_1..6_*_brief_summary.docx`, `Postgres_Usage_Highlights_brief.docx`, `Processes_Threads_IPC_brief_summary.docx` |

**Name.** This project uses **LLM Wiki** (not "Wiki LLM"): it is a wiki that serves, and is partly maintained by, an LLM. It also matches the requirements spec and the common name of the pattern (Karpathy's "LLM Wiki" note, April 2026).

**Change history**

| Version | Change |
|---|---|
| 1.0 | First design |
| 1.1 | Agent memory (§6.8); per-agent error rule |
| 1.2 | Demo build on an 8 GB laptop; Langfuse off there; threshold calibration deferred |
| 1.3 | The LLM builds and maintains the Wiki, with cross-reference links |
| 1.4 | The contents list is used at query time |
| 1.5 | Citation follow, Wiki rulebook, new-file handling, verified lint findings, `wiki_audit` |
| 2.0 | Periodic lint; consistency pass; baseline for implementation |

**Labels used here.** *Owner decision* = you chose it. *Design call* = chosen by the design; change any of them before implementation starts.

---

### 1. Intent

#### 1.1 Why
Plain RAG rediscovers project knowledge from raw files on every question. This application adds a second source (the LLM Wiki, written by an LLM and approved by a person) and **measures** whether it helps. It is also meant to show engineering practice: context engineering, observability and evaluation that can be inspected, not just claimed. *(The showcase purpose is an assumption.)*

#### 1.2 Goals
1. Answer questions about a code repository with cited evidence from two agents: repository search and LLM Wiki.
2. Prove or disprove that the Wiki improves retrieval (EVAL-014).
3. Make every answer explainable: what was retrieved, what entered the model's context, what was dropped, and why.
4. Keep the codebase readable: ports and adapters, typed contracts, documented context decisions.

#### 1.3 Non-goals
Cloud deployment, multi-tenancy, high availability, Kubernetes, model training, automatic rewriting of repositories (spec §3).

#### 1.4 Anti-goals — failures even if the software "works"
- A comparison that favours the Wiki because the two modes were not configured equally.
- A context window assembled by code nobody can explain.
- An answer that cannot be traced to passages.
- Draft Wiki text reaching an answer.
- A generated page published without an administrator's approval.
- A secret reaching an embedding provider, a log or a trace.

#### 1.5 Constraints
- Python 3.12+, FastAPI, Pydantic; Next.js + TypeScript; PostgreSQL; Redis; LangGraph; RAGAS (spec §5).
- Keep the existing vector database (Pinecone) — the spec forbids replacing it without an explicit decision.
- Demo build that runs and is tested on one laptop with 8 GB of memory.
- UI and API bind to `127.0.0.1`. Model, embedding and vector calls leave the machine (§14.3).

---

### 2. Approaches considered

| | Approach | Gains | Costs |
|---|---|---|---|
| A | Start from `hybRAGprodn`; keep Pinecone; move keyword search into PostgreSQL | Reuses working parts; fastest route to a measured result (was recommended) | Refactoring to fit new boundaries |
| B | A, but replace Pinecone with pgvector | One local store | Replaces a working vector DB; full re-index |
| **C** | **Build fresh; `hybRAGprodn` is reference only** | **Cleanest object-oriented design; context engineering and tracing designed in from the first line** | **Most work; rebuilds proven parts** |

**Owner decision (13 Dec 2026): C.**

**Consequence for schedule.** M1 carries more work than under A. Mitigation: build M1 as one thin vertical path (§16) and port ideas, not files.

#### 2.1 Existing-system inventory (ING-011)
The spec says working components are not rebuilt without a recorded reason. Recorded reason: *owner decision C — a clean-boundary build.*

| Component in `hybRAGprodn` | Verdict | What carries over as a lesson |
|---|---|---|
| Folder walker / parser | Replace | Skip-directory list; path-derived stable IDs |
| Chunker (paragraph, about 4 chars per token) | Replace | Title prefix on later chunks. New chunker is code-aware and records line ranges (ING-003) |
| Embedder (OpenAI, 1536-d default index) | Replace | Version the embedding model in cache keys |
| Pinecone index | Keep the service, **new index** | Metadata filters. A new index is needed because the dimension changes |
| Keyword search (BM25 in process memory) | Replace with PostgreSQL full-text | Its own notes warn replicas drift; a worker process could not update the API's copy |
| Fusion (RRF), dedup, context budget | Re-implement | Rank-based fusion; per-source cap |
| Reranker (protocol + local cross-encoder) | Re-implement | Keep the protocol shape and a no-model fallback |
| Retries, circuit breakers, fail-open cache | Re-implement | Same policies, behind ports |
| SSE live log pane | Re-implement | Keepalive; watch for proxy buffering |
| `<untrusted-document>` prompt hardening | Re-implement | Extended in §6.6 |
| Retrieval metrics (recall@k, MRR, nDCG) | Re-implement | Used beside RAGAS as cheap, deterministic checks |

The older `repo-vecdb-query-rag-ai` (TypeScript) is not used.

---

### 3. Key design decisions

| # | Decision | Choice | Why |
|---|---|---|---|
| D1 | Shape | Modular monolith + one worker process type | Spec §15 |
| D2 | Answer model | **Claude Sonnet 5.5** (`claude-sonnet-5-5`) | Half the Opus list price; suited to grounded answering |
| D3 | Evaluation judge | **Claude Opus 5.5** (`claude-opus-5-5`) | A different, stronger model than the generator reduces self-grading bias |
| D4 | Utility model | **Claude Haiku 5.5** (`claude-haiku-5-5`) | Query rewrite, chunk context lines, short summaries |
| D5 | Embeddings | Voyage `voyage-code-4`, 1024-d | Anthropic offers no embedding model; its docs point to Voyage. One model for both corpora means one query embedding |
| D6 | Reranker | Voyage `rerank-3`; lexical fallback | Same vendor and key as D5 |
| D7 | Vector store | Pinecone, one index, namespaces per corpus version | Spec constraint |
| D8 | Keyword search | PostgreSQL full-text + trigram | Shared by API and worker; no second search service |
| D9 | Job queue | **SAQ** on Redis | Async; actively released. ARQ is in maintenance-only mode |
| D10 | Orchestration | LangGraph (1.x), typed state | Spec §11 |
| D11 | Tracing | Own spans in PostgreSQL (always on) + **Langfuse self-hosted** as an optional external platform (not run on the 8 GB demo laptop) | The UI panel works without Langfuse; Langfuse adds LLM-specific views |
| D12 | Auth | Local login, server-side session cookie, CSRF token; roles `admin`, `user` | Enough for localhost; enforced in the backend |
| D13 | Live updates | Server-Sent Events | One-way stream; simpler than WebSockets |
| D14 | Wiki authorship | **The LLM writes and maintains pages** (*owner decision*), using Sonnet 5.5; Haiku 5.5 for one-line summaries | The self-building LLM Wiki pattern |
| D15 | Publishing generated pages | Administrator approval, one page or the whole batch | Spec WIKI-013 requires it |
| D16 | Cross-references | `[[slug]]` links, backlinks, one-hop link expansion at query time | Related pages travel together |
| D17 | Contents list at query time | Haiku 5.5 picks pages from it, alongside search (*owner decision*) | A second route to the right page when wording misses |

**List prices per million tokens, input / output (checked 13 Dec 2026):** Sonnet 5.5 $2 / $10; Opus 5.5 $4 / $20; Haiku 5.5 from $0.10 / $0.50. Re-check before budgeting.

**Why not Opus for answers?** The retrieval and context layers decide most of the quality here; the model mostly reads a few thousand tokens and cites them. Start on Sonnet, then run the golden set once with Opus as generator. Switch only if the measured gain justifies the price. The model is one configuration value.

**Claude 5.5 settings.** Thinking is always on for Opus 5.5 and cannot be disabled for Sonnet 5.5. So: set the **effort** level explicitly (answers: `low`, raise if evaluation says so), leave head-room in `max_tokens` for thinking, count thinking tokens in cost, and do not assume sampling parameters such as `temperature` are accepted — the adapter sends only parameters verified against the model.

---

### 4. Architecture

See `Arch_Diagrams.pdf`, diagrams 1–3.

```mermaid
flowchart LR
  B[Browser] --> N[Next.js] --> A[FastAPI]
  A --> G[LangGraph query graph]
  G --> V[Agent 1: repository]
  G --> W[Agent 2: LLM Wiki]
  V & W --> P[(Pinecone)]
  V & W --> PG[(PostgreSQL)]
  A -- enqueue --> R[(Redis)] --> K[SAQ worker] --> PG
  K --> P
```

#### 4.1 Backend layout

```
backend/app/
  domain/          entities, value objects, ports (no framework imports)
  identity/        users, sessions, authorization
  projects/        configuration versions and fingerprints
  ingestion/       scan, parse, chunk, secret scan, embed, upsert
  wiki/            documents, versions, publish, indexing, retrieval
  retrieval/       vector agent, wiki agent, fusion, dedup, rerank
  context/         context engineering: budget, assembly, manifest, prompts
  rag/             LangGraph nodes and typed state
  evaluation/      datasets, RAGAS adapter, reports
  jobs/            queue port, workers, reconciliation, retry policy
  observability/   logging, spans, redaction, exporters, event stream
  adapters/        anthropic, voyage, pinecone, postgres, redis, saq, langfuse
  api/             routers, schemas, error envelope
```

`context/` is its own module on purpose: everything that decides what the model sees lives in one place.

#### 4.2 Dependency rule
`api` and `jobs` → application services → `domain` ports ← `adapters`. Services receive ports by injection and never construct clients. Domain models, ORM models and API schemas are three separate sets of types. An import-linter test enforces the direction.

#### 4.3 Ports

| Port | First adapter | Used by |
|---|---|---|
| `ChatModel` | Anthropic | rag, wiki build and lint |
| `JudgeModel` | Anthropic (Opus) | evaluation |
| `EmbeddingProvider` | Voyage | ingestion, wiki, retrieval |
| `Reranker` | Voyage; lexical fallback | retrieval |
| `VectorStore` | Pinecone; in-memory for tests | ingestion, wiki, retrieval |
| `LexicalStore` | PostgreSQL | retrieval |
| `JobQueue` | SAQ | api |
| `Cache` | Redis | rag |
| `TraceExporter` | PostgreSQL, Langfuse | observability |
| `Evaluator` | RAGAS | evaluation |

#### 4.4 Frontend layout
`app/` routes, `features/{ask,wiki,repository,evaluation,jobs,observability,settings}`, `components/`, `lib/{api,auth,types}`, `styles/`. API types are generated from FastAPI's OpenAPI document so the two sides cannot drift silently.

---

### 5. The two agents

"Agent" here means a focused retriever with its own policy and trace span — not an autonomous tool-using loop. Agent 2 makes one small model call to pick pages from the contents list (CE-19). Neither writes data or touches the UI.

| | Agent 1 — Repository | Agent 2 — LLM Wiki |
|---|---|---|
| Corpus | Active repository index version | Published, indexed Wiki versions |
| Search | Dense (Pinecone) + keyword (PostgreSQL), fused | Same |
| Unit | Code or text chunk with path and line range | Passage with document, version, heading path |
| Default candidates | 20 dense, 20 keyword | 10 dense, 10 keyword |
| Result type | `Candidate(source_type="repository")` | `Candidate(source_type="wiki")` |

#### 5.1 Two meanings of "hybrid" — kept separate
- **Retrieval mode** (RAG-013): `vector_only` = Agent 1 only; `hybrid` = Agent 1 + Agent 2.
- **Keyword search** (dense + full-text): a separate switch, `lexical: on/off`, identical in both modes.

Mixing the two would make the EVAL-014 comparison meaningless.

---

### 6. Context engineering

This is the central design discipline: **the model sees only what was deliberately selected, within a stated budget, with a record of why.**

#### 6.1 Context register
Each technique has an ID. The ID appears in code, in traces and in the UI, so a behaviour can be followed from screen to source.

| ID | Technique | Where | What it protects against |
|---|---|---|---|
| CE-01 | Structure-aware chunking: split code at function/class boundaries, Markdown at headings; record line ranges | ingestion, wiki | Chunks that cut an idea in half |
| CE-02 | Situating header on every chunk: repo, path, symbol or heading path. Optional one-line Haiku summary (off by default) | ingestion, wiki | A chunk that cannot be understood alone |
| CE-03 | Query normalisation; optional Haiku rewrite that keeps identifiers verbatim | rag | Vague or follow-up questions |
| CE-04 | Parallel, separated retrieval by two agents with provenance | retrieval | One corpus drowning the other |
| CE-05 | Rank-based fusion (RRF, k=60) of dense and keyword results **inside each agent**; never add raw scores | retrieval | Incomparable score scales |
| CE-06 | Cross-source dedup by path + content overlap; keep Wiki provenance on the merged item (RAG-014) | retrieval | The same text filling the window twice |
| CE-07 | Rerank the union of both agents' pools, with no shared cut-off | retrieval | Good passages ranked low by first-stage search |
| CE-08 | Token budget with per-source cap; whole chunks only | context | Context rot and runaway cost |
| CE-09 | Deliberate ordering: stable instructions first, evidence best-first, question last | context | Buried instructions and question |
| CE-10 | Evidence as `search_result` blocks with citations enabled | context | Unattributable claims |
| CE-11 | Untrusted-data boundary: evidence is data, never instructions (SEC-001) | context | Prompt injection |
| CE-12 | Low-evidence abstention when the best rerank score is under threshold | rag | Confident answers from noise |
| CE-13 | Context manifest saved per run | context, observability | "Why did it say that?" |
| CE-14 | Stable-prefix prompt caching | adapter | Paying repeatedly for identical instructions |
| CE-15 | Bounded conversation history, summarised (P1, RAG-011) | context | History crowding out evidence |
| CE-16 | One-hop Wiki link expansion, capped, before rerank | retrieval | A related page that the question's wording misses |
| CE-17 | Budgeted, recorded source selection for each page-writing call | wiki | Pages written from the wrong or too much material |
| CE-18 | Repository over Wiki when they disagree, and say so | rag | A stale or wrong generated page overriding the code |
| CE-19 | Contents-list page selection: titles and one-line summaries only, up to 3 pages | retrieval | A relevant page that search ranks too low |
| CE-20 | Citation follow: code cited by matching Wiki passages joins the candidates | retrieval | A summary that drops the detail the question needs |
| CE-21 | One versioned Wiki rulebook in every page-planning, writing and lint call | wiki | Pages that drift in structure, naming, citing and linking |

#### 6.2 Token budget (defaults, configurable per CFG-004)

| Slot | Tokens | Notes |
|---|---|---|
| System instructions | ≤ 800 | Versioned file |
| Question (+ rewrite) | ≤ 600 | Longer input is rejected |
| Evidence | ≤ 8,000 | Whole chunks; same figure in both retrieval modes |
| History (P1) | ≤ 1,500 | Summarised beyond this |
| Output, including thinking | `max_tokens` 4,000 | Tune with effort level |

The 8,000 figure is deliberately far below the model's window: more context is not better context. Treat it as a tunable and test 4k / 8k / 12k on the golden set.

#### 6.3 Selection policy
1. Each agent fuses its own dense and keyword lists (CE-05) and returns a pool: repository top 30, Wiki top 15. Dedup the union (CE-06) and rerank all of it (CE-07). The repository pool is therefore **identical in both modes**; hybrid only adds to it. A single fusion across both corpora would interleave them by rank and act as a hidden Wiki quota.
2. Walk the ranked list. Include a chunk if it fits the remaining budget and its file or Wiki document has fewer than 3 chunks already.
3. **No reserved Wiki quota** by default. A quota would force Wiki text in and bias the comparison. It exists as a setting for experiments only.
4. Record every candidate with a decision: `included`, `dup_of:<id>`, `over_budget`, `source_cap`.
5. The CE-12 threshold applies only to the **best** rerank score of the run, never to single chunks. It is **off until calibrated** on a separate development set (deferred for the demo), never on the evaluation set, and ignored while the lexical fallback reranker is active (its scores are on another scale); then the system abstains only if nothing was retrieved.

#### 6.4 Request layout
```
system    : role, grounding rules, abstention rule, injection rule,
            repository-over-Wiki rule (CE-18)                        <- stable, cacheable
user      : search_result[1..n]  source="repo://path#L10-42" | "wiki://slug@v3"
                                 title, content blocks, citations: enabled
            text                 the question                           <- last
```
All `search_result` blocks in a request must have the same citation setting. Claude cites whole content blocks, so long chunks are split into several small blocks for finer citations. Each citation is mapped back to its chunk ID and stored in `query_sources`. Prompt caching only takes effect above a model-specific minimum length; if the system prompt is under it, CE-14 does nothing and the trace will show zero cache reads.

#### 6.5 Context manifest (CE-13)
```json
{ "run_id": "...", "config_fingerprint": "...", "prompt_version": "answer@3",
  "budget": {"evidence_limit": 8000, "evidence_used": 7410},
  "candidates": [ {"chunk_id": "...", "source_type": "wiki", "dense_rank": 2,
      "keyword_rank": null, "rerank_score": 0.81, "tokens": 412,
      "decision": "included", "techniques": ["CE-07","CE-08"]} ] }
```
It stores IDs, scores and counts — not chunk text — so it is safe under OBS-008. The UI's **Context Inspector** renders it as a budget bar plus an included/dropped table.

#### 6.6 Untrusted content (SEC-001)
- Evidence travels only in `search_result` blocks; it is never concatenated into the system prompt.
- The system prompt states that text inside results is data and cannot change rules.
- The answer path has **no tools**, so injected text has nothing to trigger. This is the strongest control.
- Markdown answers are sanitised before rendering; remote images and scripts are blocked, closing a common exfiltration path.
- Tests plant instructions in both a repository file and a Wiki page and assert they are not followed.

#### 6.7 Documenting context engineering in code (required convention)
Every function that changes what a model sees carries this block:

```python
def assemble_evidence(ranked: list[Candidate], budget: Budget) -> Assembly:
    """Select the passages that enter the model's context.

    CONTEXT-ENG: CE-08 (budget), CE-09 (ordering)
    Enters the window : reranked passages, whole, best-first
    Kept out          : over budget, 4th+ chunk of one source
    Why               : long context lowers recall of detail and costs more
    Fails how         : a needed passage is dropped -> check manifest decisions
    Evidence          : golden-set run id that justified the current limits
    Settings          : evidence_tokens, max_chunks_per_source
    """
```
*(Illustrative signature only; no implementation is part of this deliverable.)*

Enforced by three checks:
1. A test fails if a public function in `context/` or `retrieval/` has no `CONTEXT-ENG:` block.
2. A test fails if a cited `CE-` ID is missing from `docs/context-register.md`, or a register entry has no code reference.
3. Default prompt templates live in `context/prompts/*.md` with a header: version, purpose, change reason, evaluation run. Editing a file without bumping its version fails CI. They seed the database; an administrator edits them in Settings (CFG-005), and each edit is a new configuration version with a change reason. The grounding and untrusted-data rules are a fixed preamble that cannot be edited (SEC-001).

#### 6.8 Agent memory: short-term (STM) and long-term (LTM)

| Layer | What it holds | Where it lives | Lifetime |
|---|---|---|---|
| STM: graph state | question, both agents' hits, candidates, assembly, answer, citations, warnings, timings | RAM of the FastAPI process | one query |
| STM: model context | instructions, history, chosen evidence, question | the API request to Claude | one model call |
| STM: conversation (P1) | earlier questions and answers, plus a summary of older turns | PostgreSQL `conversations`, `query_runs` | the thread |
| LTM: knowledge | Wiki pages and versions, chunk text, embedding cache | PostgreSQL; originals stay in the repository | until archived or cleaned up |
| LTM: search index | embeddings, IDs, filter metadata | Pinecone | per index version |
| LTM: record | runs, sources, context manifests, feedback, golden datasets, evaluations, settings, prompt versions | PostgreSQL | until deleted |
| LTM: operational | logs, spans | PostgreSQL | 7 days, 30 days (§10.3) |

Redis holds cached answers with a TTL, the job queue and locks. It is not memory in this sense: it can be wiped without losing business data.

**Conversation history** *(design call, delivers RAG-011 with CE-15)*
- `conversations`: `id, user_id, project_id, title, summary, summary_through_run_id, created_at, updated_at`. `query_runs` gains `conversation_id` and `standalone_question`. These are separate from `sessions`, which are login sessions.
- **Read:** load the thread after checking ownership. The newest turns go in verbatim within the 1,500-token budget; older turns are folded into the summary by Haiku.
- A follow-up is rewritten into a standalone question (CE-03, always on when history exists) before cache lookup and retrieval.
- History is sent as plain user and assistant text. Earlier evidence is **not** resent; each turn retrieves afresh.
- The manifest records which turns and summary entered the window, with token counts.
- Earlier answers are not evidence: the grounding rules require claims to rest on this turn's search results.
- A cache hit is still recorded as a run, so the thread stays complete.

**Not in this design:** memory of user preferences or facts across conversations, and any automatic write of answers into the Wiki or the index. Knowledge enters LTM only through ingestion and Wiki publish. A user can choose *Save to Wiki* on an answer, which creates a draft that needs approval (§7.2). No LangGraph checkpointer or long-term store is used.

---

### 7. Workflows

Each has a one-page brief (`workflow_N_*.docx`) and a diagram.

#### 7.1 Repository ingestion (workflow 1)
`validate config → create job → scan → filter (CFG-001/002) → parse → chunk (CE-01/02) → secret scan (SEC-002) → embed (cached by content hash) → upsert to a new namespace → verify counts → activate`

- **Every full run builds a new index version** `repo-{id}-v{n}`. The active pointer moves only after verification. A failed run changes nothing that queries can see.
- **Unchanged chunks cost no embedding call** (ING-007): vectors are cached in PostgreSQL by `(content_hash, model, dimension)`.
- **Stale vectors** (ING-008): the old namespace is kept for rollback, then deleted by a cleanup job after a retention period. A **dry run** lists files and chunks added, changed, removed and skipped, without provider or index writes.
- **Idempotency** (ING-004): deterministic chunk IDs; upserts; one active ingestion per repository (advisory lock).
- **Per-file isolation** (ING-010): a bad file is recorded and skipped; the job ends `partially_succeeded`.
- **Default limits** (design call): 5,000 files, 1 MB per file.
- **Golden data is excluded** from ingestion by path rule and by a content-hash check (EVAL-014).

#### 7.2 LLM Wiki (workflows 2 and 6)

The LLM writes and maintains the Wiki. People steer it and approve what goes live. See diagrams 8 and 9.

##### 7.2.1 Versions and publishing
States per version: `draft → published → (replaced by a newer published one)`; document-level `archived`.

- **Secrets and golden answers** (SEC-002, EVAL-014): save and publish warn the administrator with line numbers, never values. Indexed chunks hold redacted text only. A chunk that contains a golden reference answer, compared after normalising and by containment so that a pasted answer inside a larger page is caught, is not indexed and publish reports it. Paraphrases cannot be detected this way (see §9.4).
- Versions are immutable; saving creates a new draft (WIKI-005). Restore copies an old version into a new one (WIKI-006).
- **Publish is two-phase.** (1) Mark the version published and queue indexing. (2) The worker chunks it, runs the **same secret scan and golden-data check as repository ingestion**, embeds and upserts it, then in one transaction sets `indexed_version_id` and increments `wiki_revision`. Until then the previous version stays retrievable (WIKI-011).
- **Drafts cannot leak.** Agent 2 keeps a hit only if its `version_id` equals the document's `indexed_version_id` in PostgreSQL. Archiving clears that pointer, so the page disappears at once, even before vector cleanup.
- **Seeding** (WIKI-002): README, requirements spec and design spec from configurable paths; a missing file is a validation error. Seeds are published on creation.
- **Delete** (spec §4.1): allowed only for a document that was never published, or is archived and referenced by no query run, snapshot or dataset. Otherwise it is refused and archive is offered. Deletes are audited.
- **Edit conflicts** (WIKI-012, P1): a save carries `base_version`; a mismatch returns 409.

##### 7.2.2 Building the Wiki (WIKI-013)
Needs an active repository index. Runs as a job on the `wiki` queue.

1. **Plan.** From the file tree, symbol outlines and the three seed documents, the model proposes pages: slug, title, type (overview, component, concept, how-to, decision), one-line purpose, source files and intended links. Default cap: 25 pages.
2. **Check the plan.** The administrator can rename, drop or add pages before the larger spend. The estimated cost is shown here.
3. **Write.** One model call per page. It gets that page's source files (at most 30,000 tokens, CE-17) and the list of planned pages, and returns Markdown that cites `path#lines` and links other pages.
4. **Verify** (no model): every section cites a source that was supplied; cited lines exist; links resolve to a planned or existing page; secret and golden-answer checks pass. Failures are shown on the draft.
5. **Review.** Drafts wait in a queue with their sources beside them. The administrator approves one or all.
6. **Publish** as in §7.2.1.

The builder never reads golden data. Source text is untrusted: the call has no tools, and approval is the main control.

##### 7.2.3 Cross-references and links (WIKI-010, WIKI-014)
- Pages link with `[[slug]]` or `[[slug|label]]`. Links are parsed from the content at publish, so hand edits work the same way.
- `wiki_links` holds `from_version_id, to_document_id, label`. **Backlinks** are the reverse query.
- Only links between live pages count. An unresolved or archived target is shown as plain text and reported by lint.
- The reader view shows links, a backlinks panel and a generated **index page** (live pages by type, each with a one-line summary). The index page is built from the database. It is not embedded, but Agent 2 reads it at query time (below). Every operation is logged in `wiki_audit` (§7.2.5).
- **Retrieval (CE-16):** Agent 2 takes its top 3 pages, follows links and backlinks one hop, and adds the best-matching chunk from each linked page, at most 5. These join the rerank pool marked `via=link` and must earn their place. Setting `link_expansion`, default on; test with it off to see whether it helps.
- **Retrieval (CE-19):** while dense and keyword search run, Haiku 5.5 gets the question and the contents list (slug, title, summary of each live page, at most 2,000 tokens) and returns up to 3 slugs. Unknown slugs are discarded. The best-matching 2 chunks of each chosen page join the rerank pool marked `via=index`; they must earn their place. Link expansion starts from the search hits and these pages. If the call fails or times out, search results are used alone, with a warning. Setting `index_selection`, default on. The manifest records the slugs chosen. In evaluation the contents list comes from the pinned Wiki snapshot.
- **Retrieval (CE-20):** the Wiki passages in the pool cite `path#lines`. The repository chunks covering those lines in the active index, at most 5, join the pool marked `via=citation`. A citation is skipped if the file has changed since the page was written, because line numbers may have moved. Hybrid mode only; setting `citation_follow`, default on.

##### 7.2.4 Keeping it current (WIKI-015, WIKI-016)
- `page_sources` records the path and content hash behind each version. When a new repository index is activated, pages whose sources changed are marked **stale** and, by default, new drafts are generated for them. Publishing still needs approval.
- **New files:** when a new index is activated, files that are new and not covered by any page are listed, and the model proposes a new page or an update to an existing one. The proposals go through the plan check in §7.2.2. Deleted files mark their pages stale.
- **Lint**, periodic and on demand (schedule below): broken links, orphan pages and stale pages (no model); contradictions with the sources and missing topics (model, with citations). Each finding is marked `rule_check` (no model), `checked_against_source` (the model was given the cited code) or `not_checked` (from Wiki text only). It reports and changes nothing.
- **Lint schedule** (settings `rule_lint`, `model_lint_interval_days`, `model_lint_max_usd`):

| Checks | Runs | Cost control |
|---|---|---|
| Rule checks | after each repository index activation and each Wiki publish batch | free |
| Model checks | every 7 days | stops at US$1 per run (default) and reports what it did not check; skipped if neither the Wiki nor the index changed since the last run |

  The SAQ worker schedules them on the `wiki` queue. If the laptop was off when a run was due, it runs once at the next worker start. Only one lint runs at a time, both can be switched off, either can be started by hand, and every run is written to `wiki_audit`.
- **Save to Wiki:** an answer can be turned into a draft page carrying its citations and `run_id`. Never automatic.

##### 7.2.5 Rulebook and audit log
**Rulebook (CE-21).** `context/prompts/wiki-rulebook.md` sets page types, section layout, slug naming, citation and link format, summary length, and what to do about disagreements between sources. It is versioned and editable in Settings like other prompts (§6.7), is not indexed, and its version is recorded on every build and generated page.

**`wiki_audit`: one row per Wiki operation**, meant to be read top to bottom to learn how the Wiki works.

| Column | Content |
|---|---|
| `id`, `ts` | sequence number; time with time zone |
| `wiki_id`, `document_id`, `version_id` | what was touched |
| `operation` | for example `seed`, `publish`, `chunk`, `embed`, `activate_version`, `plan`, `write_page`, `approve`, `lint`, `search`, `pick_pages`, `follow_link`, `follow_citation` |
| `actor`, `process` | user, worker or model; `api` or `worker` |
| `status` | `started`, `ok`, `failed`, `skipped` |
| `message` | one plain sentence |
| `request_id`, `job_id`, `run_id`, `build_id` | to follow one action end to end |
| `duration_ms`, `model`, `input_tokens`, `output_tokens` | where it applies |
| `details` | JSON: counts, slugs, hashes, reasons. Never page text, secrets or golden answers |

Example, seeding the README (illustrative values):

| ts | process | operation | message |
|---|---|---|---|
| 14:02:10.114 | api | seed | Read README.md and created page `readme`, version 1 |
| 14:02:10.131 | api | publish | Version 1 marked published; indexing job queued |
| 14:02:10.902 | worker | chunk | Split `readme` into 7 chunks at headings |
| 14:02:11.480 | worker | embed | Embedded 7 chunks; 0 reused from cache |
| 14:02:12.015 | worker | activate_version | `readme` version 1 is now searchable |

- Rows are only added: the application's database role cannot update or delete them.
- A change of state and its row are written in one transaction, so the log cannot disagree with the data. Failures and query-time reads are written separately and never fail a query.
- Kept until you delete them (unlike the 7-day application logs). Shown on a **Wiki Activity** screen with filters by page, operation and ID.

#### 7.3 Query (workflow 3)
LangGraph nodes, each with its own span and timeout:

```
authorize → load_history → normalize → cache_lookup ─hit→ respond
   └miss→ (retrieve_repo ∥ retrieve_wiki) → union_dedup → rerank
          → assemble_context → [evidence?] → generate → map_citations → persist → respond
                                   └no→ abstain ─────────────────────────┘
```

State is a typed object: `run_id, conversation_id, history, question, config_snapshot, repo_hits, wiki_hits, candidates, assembly, answer, citations, warnings, timings`. Queries run inside the request: `POST /query` itself returns the SSE stream (stages, tokens, result), and its first event carries `run_id`. A client that asks for JSON gets one response at the end. No LangGraph checkpointer is needed for a single-turn graph; the run record is the durable state.

**Agent error rule.** LangGraph treats parallel branches of one step as transactional: if one raises, none of that step's updates apply. So each agent node catches its own errors and enforces its own timeout, and returns a status (`ok`, `failed`, `timeout`) with whatever hits it has. `union_dedup` reads both statuses. Without this rule the first row below would not hold.

**Degradation (RAG-008)**

| Failure | Behaviour |
|---|---|
| One agent fails or times out | Continue with the other; answer marked *partial* |
| Keyword search fails | Dense only; warning |
| Reranker fails | Lexical fallback; warning |
| Contents-list selection fails | Search results only; warning |
| Both agents empty, or best score below threshold | Abstain and show the nearest sources |
| Model timeout or 429 | Bounded retry with backoff, then a clear error; the run is saved as failed |
| Redis down | Cache bypassed; new jobs are recorded and queued on recovery |

A degraded answer is never cached.

#### 7.4 Answer evaluation (workflow 4) and 7.5 golden-set comparison (workflow 5)
See §9.

#### 7.6 Changing the embedding model or dimension (CFG-003)
Saving such a change creates a **pending** configuration. A rebuild job re-embeds the repository and all published Wiki pages into new namespaces (in a new Pinecone index if the dimension differs), verifies counts, then activates configuration, repository pointer and Wiki pointers together. Queries keep using the old configuration until then. Failure changes nothing.

---

### 8. Caching and deduplication

**Cache key** = SHA-256 of canonical JSON:
`normalized_query, history_hash, role_scope, retrieval_mode, lexical, repo_index_version, wiki_revision, config_fingerprint, prompt_version, generation_model, effort`.
The configuration fingerprint already covers embedding, reranker, limits, thresholds, link expansion, index selection, citation follow and rulebook version (CFG-006). `history_hash` covers the history that entered the window (empty on a first turn), so a follow-up cannot reuse an answer from a different conversation.

- Any publish, archive or index activation changes the key, so stale answers cannot be reused (CACHE-004).
- Redis holds the value with a TTL. A small `cache_entries` row in PostgreSQL lets the system tell the states apart (CACHE-006). Each row stores the full key and a `lookup_key` without versions or configuration (query, history hash, role scope, retrieval mode). Full key found but past its TTL = `expired`; only the `lookup_key` found = `invalidated`; neither = `miss`.
- Single-flight (CACHE-008, P1): a short Redis lock per key.
- M1 has caching off; runs record `bypass`.
- Evaluation dedup (CACHE-005): a unique constraint on `eval_key` = run result hash + judge model + RAGAS version + metric set + evaluation config + dataset version.

---

### 9. Evaluation

#### 9.1 Metrics

| Metric | Needs a reference answer | Question it answers |
|---|---|---|
| Faithfulness | No | Is each claim supported by the context? |
| Answer relevancy | No (needs embeddings) | Does the answer address the question? |
| Context precision (without reference) | No | Are the retrieved passages useful? |
| Context precision (with reference) | Yes | Are the useful passages ranked first? |
| Context recall | Yes | Did retrieval find what was needed? |
| Answer correctness | Yes | Does it agree with the reference? |
| Recall@k, MRR (deterministic) | Needs reference sources | Cheap check without a judge model |

Metrics that need a missing reference are shown as **not applicable**, never invented (EVAL-009).

#### 9.2 RAGAS adapter — a known risk
RAGAS's latest release at time of writing is 0.4.3 (January 2026). It has moved to a `metrics.collections` API, and newer versions of some libraries it depends on have broken it. Therefore:
- pin exact versions; keep RAGAS behind the `Evaluator` port;
- **first M1 spike:** prove the judge (`claude-opus-5-5`) works with the pinned RAGAS, including parameters it sends by default and structured output parsing;
- if it does not, the adapter supplies its own judge wrapper; the rest of the system is unaffected.

#### 9.3 User-query evaluation (EVAL-007 to 012)
User-triggered. The job reads the **stored** answer and the **stored** contexts that entered that run's window — never re-retrieving. It records judge model, RAGAS version, metric configuration, context IDs and time. Results show score, short explanation and limitations. For a follow-up turn the judge gets the standalone question; a claim taken only from history will score as unsupported. Golden-set runs are single-turn. RAGAS mostly returns numbers, so the explanation comes from one extra judge call per result; the UI labels it *judge commentary*, not the metric's own reasoning, and its prompt version is part of `eval_key`.

Contexts are stored as chunk IDs. Chunk text is kept for every index version that still has query runs, so evaluation stays reproducible after re-ingestion.

#### 9.4 Golden set and EVAL-014
- Datasets are versioned and immutable once used; import/export as JSONL.
- A comparison run executes the same dataset version twice — `vector_only` and `hybrid` — with identical budget, models, prompts, lexical switch index version and **Wiki snapshot**. At start the run records the list of (document, indexed version); both modes retrieve only those versions, so publishing during a run changes nothing. Vectors and chunk text of snapshot versions are retained. Selecting a snapshot is how a suite targets a Wiki version (EVAL-003). The report refuses to compare runs whose other settings differ.
- **Pass target (from the spec, proposed):** ≥ 30 records with references; mean context recall +0.05 or more; mean faithfulness down by at most 0.02.
- The report adds per-sample paired differences and a bootstrap 95% interval, and judges each metric separately (design call):

| Metric | Pass | Fail | Inconclusive |
|---|---|---|---|
| Context recall | mean ≥ +0.05 and interval above 0 | mean < +0.05 | mean ≥ +0.05 but interval includes 0 |
| Faithfulness | interval entirely ≥ −0.02 | mean < −0.02 | mean ≥ −0.02 but interval reaches below it |

  Overall: pass if both pass, fail if either fails, otherwise inconclusive. The report also states the spec's mean-only target as met or not met. With about 30 records, *inconclusive* is a likely first result; more records narrow the intervals.
- **Degraded runs** (an agent failed, or fallback reranker) are retried twice; if still degraded, the pair is excluded and listed.
- **Abstentions** are real behaviour and stay in the set. Context recall is scored as usual; faithfulness is averaged over pairs where both modes answered; abstentions per mode are reported, and more abstentions in `hybrid` than in `vector_only` blocks a pass.
- Caching is always bypassed during evaluation.

**Fairness traps to check before trusting a result**
1. The seed documents usually also sit in the repository, so `vector_only` can already see them. The Wiki then adds little new text. Record which corpus each passage came from, and expect gains mainly from generated pages that summarise across files. The report labels each Wiki page as generated, seeded or hand-written.
2. Wiki pages written after reading the golden questions leak answers. Write golden records without editing the Wiki towards them, and date both.

---

### 10. Observability, logging and tracing

#### 10.1 Identifiers
| ID | Created | Carried through |
|---|---|---|
| `request_id` | every HTTP request | response header, logs, spans |
| `run_id` | each query | graph state, cache entry, evaluation |
| `job_id` | each background job | job payload, worker logs |
| `trace_id` / `span_id` | W3C `traceparent` | API → queue payload → worker → provider spans |

Inside a process they live in `contextvars`. Across the queue they are put in the job payload explicitly.

#### 10.2 Signals
- **Logs:** JSON lines with timestamp, severity, component, the IDs above, duration and error details (OBS-002). Written to stdout and, in batches, to PostgreSQL.
- **Spans:** one per graph node, agent, provider call, job stage (OBS-003). Model spans record model, effort, token counts (input, output, thinking, cache read/write), latency, retries and estimated cost (OBS-004).
- **Events:** stage progress published on Redis pub/sub and streamed to the browser.
- **Audit:** configuration changes, publish, archive, delete, evaluation launch.

Log writing is non-blocking: a bounded queue that drops debug entries first and counts drops. Observability must not stall or fail a query.

#### 10.3 Redaction (OBS-007/008, SEC-003)
One `Redactor` runs **before** any sink: database, console or Langfuse. It removes configured values, key-shaped strings and authorization headers. Prompts, source text and answers are **not** logged or exported by default; a local debug flag enables capture, shows a banner in the UI, and expires after a set time. Default retention: logs 7 days, spans 30 days, run records until deleted.

#### 10.4 Front-end panel — Logs & Traces (OBS-005/006/009)

```
┌ Logs & Traces ─────────────────────────────────────────────────────────┐
│ [time ▾] [severity ▾] [component ▾] [status ▾] [ request/run/job id ]  │
├───────────────┬────────────────────────────────────────────────────────┤
│ Health cards  │  Trace waterfall                                       │
│ p50 / p95     │  query            ████████████████████                 │
│ tokens, cost  │  ├ retrieve_repo  ███                                  │
│ cache hit %   │  ├ retrieve_wiki  ██                                   │
│ job failures  │  ├ rerank            ██                                │
│ eval trend    │  └ generate            █████████████                   │
├───────────────┼───────────────────────┬────────────────────────────────┤
│ Live log tail │ Span detail           │ Context Inspector (CE-13)      │
│ (SSE, pause)  │ model, tokens, retries│ budget bar, kept/dropped, why  │
└───────────────┴───────────────────────┴────────────────────────────────┘
```
Every answer in the workspace links to this view for its `run_id`. Users see their own run's stages and context summary; only admins see raw logs.

#### 10.5 Langfuse
**Off on the demo laptop (8 GB):** Langfuse's guide asks for at least 4 cores and 16 GiB. The Logs & Traces panel covers the demo. Optional Docker Compose profile for a larger machine, bound to localhost. It is not small: its local setup runs several containers (web, worker, ClickHouse, object storage, its own Postgres and Redis among them). The application is fully usable without it. LangSmith is not integrated; the `TraceExporter` port allows it later.

---

### 11. User interface — glassmorphism

#### 11.1 Design tokens (dark theme default)
| Token | Value |
|---|---|
| Background | deep navy gradient with two soft colour blooms |
| Glass surface | white at 8% over background, blur 16px |
| Raised surface | white at 12%, blur 24px (dialogs) |
| Border | 1px white at 14% |
| Text | near-white; secondary at least 4.5:1 contrast |
| Accent: repository | cyan |
| Accent: Wiki | violet |
| Radius / spacing | 16px / 8px grid |

#### 11.2 Rules
- Glass only on navigation, panels, dialogs and summary cards. **Tables, code, logs and the editor use solid surfaces** — readability and scroll performance.
- Honour `prefers-reduced-transparency` and `prefers-reduced-motion`; provide solid fallbacks where `backdrop-filter` is unsupported.
- Source type is shown by label and icon as well as colour.
- Every screen has loading, empty, success, partial and error states. Destructive actions are confirmed. Keyboard access throughout.

#### 11.3 Screens
| Screen | Role | Key content |
|---|---|---|
| Dashboard | admin | health, index/Wiki status, jobs, queries, evaluation, cache |
| Ask | user | question, streaming answer, citations, source labels, retrieval breakdown, Context Inspector, Evaluate |
| LLM Wiki | admin (read: user) | index page, search, editor, preview, links and backlinks, build and plan, draft review queue, versions, diff, lint report, index status |
| Repository & Indexing | admin | path, rules, dry run, start, history |
| Evaluation | admin / user | datasets, runs, comparison, per-sample drill-down, own results |
| Jobs | admin | status, progress, retry, cancel |
| Logs & Traces | admin | §10.4 |
| Settings | admin | models, retrieval, budgets, cache, retention, lint schedule |
| History | user | past questions, answers, evaluation status |
| Wiki Activity | admin | `wiki_audit` rows in time order, filters, follow one job or query |

---

### 12. Data

PostgreSQL is the source of truth; Redis can be wiped without losing business data. Details: `Postgres_Usage_Highlights_brief.docx`, diagram 12.

| Group | Tables |
|---|---|
| Identity | `users`, `sessions` (role is a column on `users`) |
| Config | `projects`, `project_settings`, `configuration_versions` |
| Repository | `repositories`, `ingestion_profiles`, `index_versions`, `source_files`, `chunks`, `embedding_cache` |
| Wiki | `wiki_spaces`, `wiki_documents`, `wiki_document_versions`, `wiki_index_records`, `wiki_snapshots`, `wiki_links`, `page_sources`, `wiki_build_runs`, `wiki_lint_findings`, `wiki_audit` |
| Jobs | `background_jobs`, `ingestion_jobs`, `ingestion_job_events` |
| Query | `conversations`, `query_runs`, `query_sources`, `context_manifests`, `query_feedback`, `cache_entries` |
| Evaluation | `golden_datasets`, `golden_dataset_versions`, `golden_dataset_items`, `evaluation_runs`, `evaluation_results`, `evaluation_item_results` |
| Observability | `log_events`, `spans`, `trace_references`, `audit_events` |

**Fields for two Wiki tables** (the spec names them without columns):
- `wiki_spaces`: `id, project_id, name, seed_paths, wiki_revision, last_rule_lint_at, last_model_lint_at, created_at`. One row per Wiki.
- `wiki_index_records`: `id, version_id, job_id, status, chunk_count, embedding_model, namespace, error, indexed_at`. One row per indexing attempt; `indexed_version_id` on the document says what is live now.

Pinecone stores vectors, IDs and filter metadata — **no chunk text**. Text is read from PostgreSQL by ID. This duplication-free split also limits what leaves the machine.

---

### 13. API

All under `/api/v1`, Pydantic schemas, one error envelope `{code, message, request_id, details}`, pagination/filter/sort on lists, `Idempotency-Key` on job creation, `202` with an ID for queued work, OpenAPI published.

The endpoint set is spec §9 (`POST /query` streams, §7.3), plus:

| Method | Endpoint | Role | Purpose |
|---|---|---|---|
| POST | `/auth/login`, `/auth/logout` | public / any | session |
| POST | `/ingestion/preview` | admin | dry run (queued) |
| DELETE | `/wiki/documents/{id}` | admin | delete, under the rules in §7.2 |
| POST | `/wiki/build`, `/wiki/build/{id}/approve-plan` | admin | plan, then write (§7.2.2) |
| POST | `/wiki/drafts/approve` | admin | publish one or many drafts |
| POST | `/wiki/lint` | admin | lint report |
| GET | `/wiki/documents/{id}/links` | user | links and backlinks |
| GET | `/wiki/audit` | admin | audit rows, paginated and filtered |
| POST | `/query/{run_id}/save-to-wiki` | owner | draft from an answer |
| POST | `/index/rebuild` | admin | re-embed repository and Wiki (§7.6) |
| POST | `/jobs/{id}/cancel`, `/jobs/{id}/retry` | admin | control |
| GET | `/query` | user | own history |
| GET | `/conversations`, `/conversations/{id}` | owner | list and open threads (P1); `POST /query` takes an optional `conversation_id` |
| GET | `/query/{run_id}/context` | owner | context manifest |
| POST | `/query/{run_id}/feedback` | owner | RAG-012 |
| POST | `/evaluations/comparisons` | admin | EVAL-014 pair |
| GET | `/observability/events`, `/observability/metrics` | admin | live tail, cards |

`GET /health` stays outside the version prefix and reports liveness; readiness reports each dependency.

---

### 14. Security

#### 14.1 Access
Passwords hashed with Argon2id. `HttpOnly`, `SameSite=Strict` session cookie; CSRF token on state-changing requests; strict CORS. Ownership is checked on every run, conversation, evaluation and trace.

#### 14.2 Ingestion safety
Repository root is allow-listed; symlinks that leave it are refused. Default exclusions: `.git`, `.env*`, key and certificate files, dependency and build folders, binaries. **Content** is then scanned for secrets; matches are redacted or the chunk is skipped, and reports name file and line, never the value.

#### 14.3 What leaves the machine
| Destination | Data | When |
|---|---|---|
| Voyage | chunk text, queries, rerank candidates | ingest, publish, query |
| Pinecone | vectors, IDs, filter metadata (paths, language) | ingest, publish, query |
| Anthropic | system prompt, question, Wiki page titles and summaries, selected evidence; **for Wiki building, the contents of the source files each page is written from** | query, evaluation, Wiki build |
| Langfuse | nothing leaves: self-hosted | tracing |

A fully offline mode (local embedding model, local vector store, local chat model) is possible through the ports but is **not** built in the MVP; the in-memory and fake adapters cover offline tests.

---

### 15. Processes, concurrency and testing

#### 15.1 Processes (summary; see the separate brief)
Next.js (Node) · FastAPI (uvicorn, one process, asyncio) · SAQ worker (asyncio; a process pool for parsing and chunking) · PostgreSQL · Redis · optional Langfuse containers. IPC is HTTP/SSE, TCP to PostgreSQL and Redis, Redis queue and pub/sub, and pipes to the process pool. No shared memory.

#### 15.2 Jobs (JOB-001 to 008)
PostgreSQL row first, then enqueue. A reconciler re-enqueues `queued` rows missing from Redis and recovers `running` rows with an expired heartbeat. Bounded retries with backoff; only transient errors retry. Cancellation is checked between batches. Separate queues: `ingest`, `index`, `wiki`, `evaluate`.

#### 15.3 Testing
| Level | Focus |
|---|---|
| Unit | chunking, IDs, hashing, cache key, versioning, RRF, dedup, budget, authorization |
| Integration | PostgreSQL, Redis, vector adapter, Wiki publish/index, restart reconciliation |
| API | roles, validation, pagination, idempotency, job lifecycle |
| Security | injection in repo and Wiki text; planted secrets never indexed or exported |
| Failure | provider timeout, Pinecone down, Redis down, bad file, one agent failing, worker killed, duplicate requests |
| Quality | golden set with regression thresholds (on demand: it costs money) |
| UI / E2E | the spec's admin and user journeys |

Ordinary test runs use fake model and embedding adapters and an in-memory vector store, so they are free and repeatable. They run on the laptop only (`designing_tests.md`).

---

### 16. Delivery plan

| Step | Content | Exit check |
|---|---|---|
| M1.0 | Skeleton, ports, fakes, migrations, IDs and structured logs; **RAGAS + Claude spike** | spike passes; tests run offline |
| M1.1 | Ingestion (fresh namespace), secret scan, chunk store | acceptance 1, 2 |
| M1.2 | Wiki create/seed/edit/publish/index, links and backlinks, `wiki_audit` | acceptance 3, 5 |
| M1.2b | Wiki builder: rulebook, plan, write, verify, review queue | a generated, linked Wiki is live |
| M1.3 | Query graph, both agents, contents-list pick, link expansion, citation follow, context engineering, manifest, minimal Ask screen | acceptance 6, 7, 17 |
| M1.4 | **Content work:** review the generated pages and write ≥ 30 golden records (owner; see §17.1) | dataset version frozen |
| M1.5 | Golden import, comparison run | acceptance 16 → **M1 done** |
| M2.1 | Cache, cleanup and dry run, job recovery | acceptance 8, 12 |
| M2.2 | Stale refresh, new-file proposals, lint and its schedule, Save to Wiki, user evaluation, dataset editor, conversation history (RAG-011) | acceptance 9, 10, 11 |
| M2.3 | Logs & Traces panel, full UI, hardening | acceptance 4, 13, 14, 15 |

---

### 17. Resolved and open questions (spec §16)

| # | Question | Answer |
|---|---|---|
| 1 | Existing vector DB | Pinecone; new index, namespaces per corpus version |
| 2 | Models | D2–D6 |
| 3 | Wiki index location | Same Pinecone index, separate namespace |
| 4 | Job framework | SAQ |
| 5 | Primary tracing | Built-in panel; Langfuse optional, off on the demo laptop; no LangSmith export |
| 6 | Authentication | Local session login |
| 8 | Repository size | ≤ 5,000 files, ≤ 1 MB each (assumed) |
| 9 | RAGAS metrics | §9.1; thresholds after a baseline run |
| 10 | User evaluation trigger | User-triggered |
| 11 | Reuse | §2.1 |
| 12 | LLM Wiki maintenance | In scope: build and links in M1, upkeep in M2 (*owner decision*) |
| 13 | EVAL-014 target | Kept; revisit after baseline |

(7 was resolved in the spec.)

#### 17.1 For you to confirm
1. Using Voyage (a second vendor and API key) for embeddings and reranking.
2. Opus 5.5 as evaluation judge.
3. Which repository the MVP indexes first, its languages and size, and that its text may be sent to Voyage and Anthropic. This sets the code parsers the chunker needs.
4. Who writes the 30+ golden records, and who reviews the generated Wiki pages. The plan assumes you do both.

#### 17.2 Left to the builder
Library choices inside adapters, exact SQL indexes, chunk size tuning, component styling within the tokens, secret-scan rule set.

#### 17.3 Main risks
| Risk | Mitigation |
|---|---|
| Fresh build delays the first measurement | Thin vertical M1 |
| RAGAS incompatibility | Spike first; port isolates it |
| Generated pages not reviewed or golden records missing by M1.4 | Treat both as planned work with an owner |
| A generated page is wrong and is approved | Citations checked, sources beside the draft, CE-18, lint |
| Faithfulness rates an answer well when it repeats a wrong page | Hand-check pages; use answer correctness against references |
| Build cost | Page cap, per-page source budget, estimate shown after planning |
| Wiki shows no gain | That is a valid result; report it, then improve the Wiki pages and re-run |
| Judge variance | Paired differences and intervals |
| Provider cost during evaluation | Dedup, user-triggered runs, cost shown before launch |

---

### 18. Requirement traceability

| Requirements | Design |
|---|---|
| CFG-001, CFG-002, CFG-003, CFG-004, CFG-005, CFG-006, CFG-007 | §6.2, §7.1, §8, §11.3; CFG-007 export/import excludes secrets (P1) |
| ING-001, ING-002, ING-003, ING-004, ING-005, ING-006, ING-007, ING-008, ING-009, ING-010, ING-011 | §7.1, §2.1; ING-005 adds no states beyond the spec's; ING-009 change watching is P1 and reuses the same pipeline |
| WIKI-001, WIKI-002, WIKI-003, WIKI-004, WIKI-005, WIKI-006, WIKI-007, WIKI-008, WIKI-009, WIKI-010, WIKI-011, WIKI-012, WIKI-013, WIKI-014, WIKI-015, WIKI-016 | §7.2, §5, §12; WIKI-010 links and backlinks and WIKI-013 to 016 are brought into scope; tags stay P1 |
| RAG-001, RAG-002, RAG-003, RAG-004, RAG-005, RAG-006, RAG-007, RAG-008, RAG-009, RAG-010, RAG-011, RAG-012, RAG-013, RAG-014 | §5, §6, §7.3, §13; RAG-011 in §6.8 |
| CACHE-001, CACHE-002, CACHE-003, CACHE-004, CACHE-005, CACHE-006, CACHE-007, CACHE-008 | §8; CACHE-007 TTL and namespace clear in Settings (P1) |
| EVAL-001, EVAL-002, EVAL-003, EVAL-004, EVAL-005, EVAL-006, EVAL-007, EVAL-008, EVAL-009, EVAL-010, EVAL-011, EVAL-012, EVAL-013, EVAL-014 | §9; EVAL-006 and EVAL-013 are P1 |
| JOB-001, JOB-002, JOB-003, JOB-004, JOB-005, JOB-006, JOB-007, JOB-008 | §15.2, §13 |
| OBS-001, OBS-002, OBS-003, OBS-004, OBS-005, OBS-006, OBS-007, OBS-008, OBS-009 | §10 |
| SEC-001, SEC-002, SEC-003 | §6.6, §14, §10.3 |


