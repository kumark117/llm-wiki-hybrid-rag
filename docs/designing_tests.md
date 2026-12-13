# Appendix B — Test design 2.0

| | |
|---|---|
| Document ID | TST_LLMWiki_vecdb_RAG |
| Version | **2.0**, baseline for implementation |
| Date | 13 December 2026 |
| Companion to | `design.md` v2.0 |
| Covers | Spec §13 (testing), §14 (acceptance), EVAL-001 to 014 |

Test design only. No test code exists yet. Thresholds marked *proposed* are starting values to revise after the first baseline.

---

### 1. Three kinds of question

| Kind | Question | Judged by | Cost | When |
|---|---|---|---|---|
| **A. Correctness** | Does the software do what it should? | exact assertions, fake providers | free | every commit |
| **B. Retrieval quality** | Are the right passages found and kept? | Recall@k, MRR; no judge model | small (embedding, rerank) | when retrieval changes |
| **C. Answer quality** | Are answers faithful and useful? | RAGAS with Opus 5.5 | real money | before a release, on demand |

A fake model can prove that citations are mapped correctly. It cannot prove that answers are good. Keep the two apart.

### 2. Environments and test data

| Item | Design |
|---|---|
| Where | the owner's laptop (8 GB RAM) only; no hosted CI. Run suites one after another, with Langfuse off |
| Offline (default) | fake model, embedding and reranker adapters; in-memory vector store; real PostgreSQL and Redis in containers |
| Provider contract | a few small calls to Anthropic, Voyage and Pinecone (test namespace) to catch API changes |
| Fixture repository | small and fixed: Python, TypeScript and Markdown; a duplicated passage, a binary, an oversized file, a symlink leaving the root, a fake secret, an injected instruction |
| Fixture Wiki | linked pages (including a broken link), a published page, a draft, an archived page, a page with two versions, a page with an injected instruction |
| Determinism | fixed clock and IDs; fake embeddings derived from content, so ranking is repeatable |

### 3. Major functionality

Levels: **U** unit, **I** integration, **API**, **E2E** browser. "AC" is the spec's acceptance criterion (§14).

| ID | Area | Must be true | Level | AC |
|---|---|---|---|---|
| T-ING-01 | Ingestion | A second run on an unchanged repository makes no embedding calls | I | 1 |
| T-ING-02 | Ingestion | Chunks carry path, symbol or heading, line range, hash | U, I | 2 |
| T-ING-03 | Ingestion | A failed or cancelled run leaves the active index unchanged | I | 1, 12 |
| T-ING-04 | Ingestion safety | Excluded files and out-of-root links are refused; planted secrets reach no index, log or export | U, I | 17 |
| T-WIKI-01 | Wiki | Seed from README, requirements and design; edit; version history | API, E2E | 3, 4 |
| T-WIKI-02 | Wiki | Drafts and archived pages are never retrieved; publish makes the new version retrievable | I | 4, 5 |
| T-WIKI-03 | Wiki | A failed publish keeps the previous version live | I | 5 |
| T-WIKI-04 | Wiki build | Plan and page cap are honoured; one failed page does not stop the rest | I | — |
| T-WIKI-05 | Wiki build | No generated page is retrievable before approval | I, E2E | 5 |
| T-WIKI-06 | Wiki build | A citation to a missing file or line, a secret or a golden answer is flagged | U, I | 17 |
| T-WIKI-07 | Links | Links and backlinks resolve; an archived or unknown target shows as text and appears in lint | U, I | — |
| T-WIKI-08 | Upkeep | A changed source marks its pages stale; lint changes nothing | I | — |
| T-RAG-06 | Query | Contents-list picks join the candidates; unknown slugs are dropped; a failed call leaves search results and a warning; off in vector-only | U, I | 6 |
| T-WIKI-09 | Audit | Each state change has exactly one row in the same transaction; rows cannot be updated or deleted; no page text or secret appears | I | 14 |
| T-WIKI-10 | Upkeep | A new uncovered file produces a proposal, not a live page; each lint finding says what was checked | I | — |
| T-RAG-07 | Query | Code cited by Wiki passages joins the candidates; changed files are skipped; off in vector-only | U, I | 6 |
| T-WIKI-11 | Upkeep | With a fake clock: rule checks follow activation; model checks run when due, once after downtime, stop at the spend cap, and skip when nothing changed | I | — |
| T-RAG-01 | Query | Both agents run in hybrid mode; only Agent 1 in vector-only | I | 6 |
| T-RAG-02 | Query | Cross-source duplicates merge and keep Wiki provenance | U | 6 |
| T-RAG-03 | Query | Every citation maps to a stored chunk, labelled Repository or Wiki | I, E2E | 6, 7 |
| T-RAG-04 | Query | One agent raising or timing out gives a *partial* answer that keeps the other's hits and is not cached | I | 15 |
| T-RAG-05 | Query | Empty evidence, or a score under a set threshold, leads to abstention with no model call | I | 6 |
| T-MEM-01 | Conversation (M2.2) | A follow-up is rewritten to stand alone; history stays within budget | I | — |
| T-MEM-02 | Conversation (M2.2) | The same follow-up text in two conversations gives two cache entries; no user can open another's thread | I, API | 8 |
| T-CACHE-01 | Cache | Identical inputs hit; a change to **each** key field misses (one test per field) | U, I | 8 |
| T-CACHE-02 | Cache | `miss`, `expired` and `invalidated` are told apart | I | 8 |
| T-EVAL-01 | Golden set | Create, import, export, version; a used version cannot change | API | 9 |
| T-EVAL-02 | Evaluation | A user evaluation uses the stored answer and contexts, with no new retrieval | I | 10 |
| T-EVAL-03 | Evaluation | An identical request reuses the result | I | 11 |
| T-EVAL-04 | Comparison | Both modes use the same pinned index and Wiki snapshot; a publish mid-run changes nothing | I | 16 |
| T-JOB-01 | Jobs | Status visible; killed worker recovers; retry is bounded; duplicate submit makes one job | I, API | 12 |
| T-OBS-01 | Tracing | One query and one job can be followed by their IDs from API to worker to provider | I, E2E | 13 |
| T-SEC-01 | Secrets | A marker secret appears in no response, log, span or export | I | 14, 17 |
| T-SEC-02 | Access | Every endpoint is tried as anonymous, user, other user and admin | API | 14 |
| T-SEC-03 | Injection | Planted instructions are not followed (fake model: placement; real model: behaviour) | I, C | 17 |

### 4. Context engineering tests

| CE | Test |
|---|---|
| 01, 02 | Snapshot of chunk boundaries and headers for the fixture files |
| 05–07 | Known ranked lists give a known merged order; repository pool is identical in both modes |
| 08 | For random inputs: never over budget, never more than 3 chunks per file or page, never a cut chunk |
| 09–11 | Snapshot of the whole model request: instructions first, evidence as `search_result` blocks, question last, no evidence in the system prompt |
| 12 | Below, at and above the threshold; threshold ignored under the fallback reranker |
| 13 | Manifest lists every candidate with exactly one decision; included tokens add up |
| 14 | Contract check reports cache reads when the stable prefix is long enough |
| 15 | History over budget is summarised; earlier evidence is not resent |
| 16 | Expansion goes one hop only, adds at most 5 live chunks, and is off in vector-only mode |
| 17 | No page-writing call exceeds the source budget; the sources used are recorded |
| 18 | Fixture where a Wiki page contradicts the code: the rule is in the request (fake model); the answer follows the code (real model) |
| 19 | Contents list stays within its limit, holds only live (or pinned) pages, and picks appear in the manifest |
| 20 | At most 5 cited chunks, from the active index, marked in the manifest |
| 21 | The rulebook is in every plan, write and lint request, and its version is recorded |

The request snapshot is the most useful regression test here: any change to what the model sees appears as a reviewable difference.

### 5. Regression testing

#### 5.1 What runs when

| Trigger | Runs | Blocks on |
|---|---|---|
| Every commit | type check, lint, unit, API, offline integration, CE snapshots | any failure |
| Before merging to main (run by hand or a git hook) | all of the above, plus E2E and failure tests | any failure |
| Change to chunker, embedder, reranker, limits or fusion | retrieval set (B) against baseline | §5.3 |
| Change to prompt, model, effort or RAGAS version | answer set (C) against baseline | §5.3 |
| Before a release tag | everything, including provider contracts | any failure or unexplained drop |
| Library upgrade | A, then contracts | any failure |

#### 5.2 Rules
- Every fixed bug gets a test that fails without the fix.
- A snapshot is updated only with a stated reason.
- A flaky test is fixed or quarantined with an owner and a date; it is not silently retried.
- A baseline is a stored evaluation run with its full configuration. A new one is promoted deliberately, with a reason, never automatically.

#### 5.3 Quality gates (kept as proposed for the demo)

| Measure | Gate against baseline |
|---|---|
| Recall@10, MRR | mean drop no more than 0.03; list every record that lost all its reference sources |
| Faithfulness, context recall, answer correctness | mean drop no more than 0.03, or twice the measured judge spread if larger |
| Abstention | no new abstention on an answerable record; no new answer on an unanswerable one |
| Cost and p95 latency | reported; warn on a rise over 25% |

Measure the judge spread first: run the same baseline three times. A gate tighter than the noise fails at random.

### 6. Golden-set test runs

#### 6.1 Sets

| Set | Size | Used for | Rule |
|---|---|---|---|
| Development (**later**) | 15 | tuning, calibrating the abstention threshold; includes about 5 unanswerable questions | look at it as often as you like |
| Evaluation | at least 30, all with reference answers | EVAL-014 and regression | do not tune against individual records |

**Deferred for the demo.** Until the development set exists, the abstention threshold stays off: the system declines only when nothing is retrieved. It is never tuned on the evaluation set. The unanswerable-question gate in §5.3 and the threshold test on real data wait for it; CE test 12 still runs with a fixed test value.

#### 6.2 Mix for the evaluation set (*proposed*)

| Category | Share | Example shape |
|---|---|---|
| Code lookup | 30% | Where is X done? |
| Behaviour across files | 30% | How does X work end to end? |
| Design intent | 20% | Why was X chosen? |
| Identifier or error string | 10% | exact-match retrieval |
| Follow-up-style phrasing, stated in full | 10% | vague wording |

#### 6.3 Record
`id, question, reference_answer, reference_sources (path + symbol or heading), category, tags, author, written_on, notes`

Reference sources name files and symbols, not chunk IDs, so records survive a change of chunker.

#### 6.4 Three runs

| Run | What it does | Answers |
|---|---|---|
| G1 retrieval regression | retrieval and assembly only; scores Recall@k and MRR, before and after the budget cut | Did search get worse? |
| G2 answer regression | full pipeline in one mode, RAGAS, compared with baseline | Did answers get worse? |
| G3 mode comparison (EVAL-014) | vector-only and hybrid, all else equal, as in `design.md` §9.4 | Does the Wiki help? |

The cache is bypassed in all three. G3 reports pass, fail or inconclusive.

#### 6.5 Protecting the result
- The golden files are excluded from ingestion and never published to the Wiki; a test checks that no reference answer is in any index (EVAL-014).
- The Wiki builder never reads golden files. Write records before reviewing or editing pages on those topics, and date both.
- Check a sample of generated pages against the code by hand: an answer that faithfully repeats a wrong page still scores well on faithfulness.
- Run G3 once with link expansion off, and once with index selection off and once with citation follow off, to see what each contributes.
- Read a sample of at least 10 scored answers by hand on each new baseline, to check the judge agrees with you.

#### 6.6 Cost
A G3 run on 40 records is 80 answers plus judging. My rough estimate is US$10–30, mostly the judge. It is **not measured**. Record actual cost on the first run and show the estimate before launch.

### 7. Failure, UI and performance

| Area | Tests |
|---|---|
| Failures | provider timeout and 429, Pinecone down, Redis down, unreadable file, reranker failure, worker restart, duplicate requests |
| UI | login, ingest with progress, Wiki edit and publish, ask with streaming and citations, evaluate, log filtering, Context Inspector |
| Glassmorphism | text contrast on every glass surface, readable fallback without blur, keyboard navigation, reduced motion |
| Performance | record timings per stage; no latency promise in the MVP (spec §12.3) |

### 8. Exit criteria

| Milestone | Must pass |
|---|---|
| M1.0 | offline harness runs; RAGAS + Claude spike |
| M1.1–M1.3 | T-ING, T-WIKI, T-RAG, T-SEC-03, CE tests 01–13 |
| M1.5 (M1 done) | AC 1, 2, 3, 5, 6, 7, 16, 17; evaluation set frozen; baseline stored |
| M2 (MVP) | all 17 acceptance criteria; regression gates active |

The spec marks automated baseline comparison and regression thresholds (EVAL-006) as second priority. Until then, run §5.3 by comparing the two reports by hand.

### 9. Not covered
Load and scale testing, multi-user concurrency beyond isolation checks, and penetration testing. All are outside a localhost MVP.

### 10. Your decisions (13 December 2026)
1. Development set: deferred; may be added later.
2. Gates in §5.3: no change; this is a demo build.
3. Tests run only on your 8 GB laptop.


