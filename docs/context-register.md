# Context register

Every technique has an ID that appears in code (`CONTEXT-ENG:` blocks), traces and the UI. `tests/test_context_register.py` fails if a
cited ID is missing here, if a row here has no code reference, or if a public function in `context/` or `retrieval/` has no block.

| ID | Technique | Where in code |
|---|---|---|
| CE-01 | Structure-aware chunking with line ranges | `ingestion/chunker.py: chunk_text` |
| CE-02 | Situating header on every chunk | `ingestion/chunker.py: make_header` |
| CE-03 | Query normalisation; Haiku standalone rewrite | `context/history.py: standalone_request`, `rag/history.py` |
| CE-04 | Parallel, separated retrieval with provenance | `retrieval/repository_agent.py`, `retrieval/wiki_agent.py`, `retrieval/common.py` |
| CE-05 | Rank-based fusion (RRF, k=60) inside each agent | `retrieval/common.py: rrf` |
| CE-06 | Cross-source dedup keeping Wiki provenance | `retrieval/dedup.py: dedup` |
| CE-07 | Rerank the union of both pools, no shared cut-off | `retrieval/rerank.py: rerank_pool` |
| CE-08 | Token budget with per-source cap, whole chunks | `context/assembly.py: assemble_evidence` |
| CE-09 | Deliberate ordering: instructions, evidence best-first, question last | `context/request.py`, `context/assembly.py` |
| CE-10 | Evidence as `search_result` blocks with citations | `context/request.py: build_answer_request` |
| CE-11 | Evidence is data, never instructions | `context/request.py: build_answer_request` |
| CE-12 | Low-evidence abstention | `context/assembly.py: should_abstain` |
| CE-13 | Context manifest per run | `context/assembly.py: build_manifest` |
| CE-15 | Bounded, summarised conversation history | `context/history.py: fit_history, summary_request` |
| CE-16 | One-hop Wiki link expansion, capped | `retrieval/wiki_agent.py` |
| CE-17 | Budgeted, recorded source selection per page-writing call | `wiki/builder.py: gather_sources` |
| CE-18 | Repository over Wiki when they disagree | `context/request.py` (fixed preamble) |
| CE-19 | Contents-list page selection | `retrieval/wiki_agent.py` |
| CE-20 | Citation follow | `retrieval/wiki_agent.py` |
| CE-21 | One versioned Wiki rulebook in every Wiki call | `wiki/builder.py: system_prompt` |

## Planned (not yet in code; ignored by the test)

| ID | Technique | Milestone |
|---|---|---|
| CE-14 | Stable-prefix prompt caching | adapter code is UNVERIFIED (needs a real key) |
