# Demo script: does the LLM Wiki help? (about 8 minutes)

Audience: a CEO. Goal: show the whole loop on a real repository, then the measured gain from the Wiki, and be straight about what the test does and does not prove.

## Before you press record (5 minutes)
1. API and UI running: http://127.0.0.1:3000 (UI) and 127.0.0.1:8000 (API). Real providers on (`APP_USE_REAL_PROVIDERS=1`).
2. Open http://127.0.0.1:3000/login in a clean browser window, zoom to 125%, close other tabs, turn on Do Not Disturb.
3. Do **not** show `backend/.env`, the Voyage / Pinecone / Anthropic dashboards, or any key. Log in as `admin` (the password is typed, not shown on screen; use the password field).
4. Budget: about US$3.88 of the US$7 cap is left. The live parts below cost about US$0.10 in total. A fresh 32-question run costs about US$2.4 and takes about 15 minutes, so show the saved report instead, and say so.

## Shot list

**1. The idea (30 s), on the Dashboard**
"We point an AI assistant at a code repository. It has two sources: the code itself, and a Wiki that the AI writes about the code and a human approves. The question: does the Wiki actually make answers better, or is it just extra text?"

**2. The repository (45 s), Repository screen**
Show the indexed repo (`repo-vecdb-query-rag-ai`: 22 files, 59 chunks) and the index version. "The code is split into chunks, embedded and stored in a vector database. Nothing is sent anywhere without our say-so, and total spend is capped at US$7."

**3. The Wiki: AI writes, human approves (1.5 min), Wiki and Wiki Activity screens**
- Wiki screen: 18 pages (3 seed pages, 15 AI-written pages). Open `query-pipeline`. Point at the line citations after each claim.
- Wiki Activity: every action is in an append-only audit log (create, plan, approve). "The AI proposed 15 pages for US$0.24. Each passed an automatic check that every claim cites real source lines. A person approved them before they went live."

**4. Ask the same question both ways, live (2 min), Ask screen**
Use a design question, where the Wiki helps most. Ask each in turn with the mode switch set to **Repository only**, then **Hybrid (repository + Wiki)**:
- "Why is chunk text stored in the Pinecone metadata?"
- "Does the query filter by repository?"
Open the **Context Inspector** for each. Show that the hybrid answer pulls in Wiki passages (the design and indexing pages) next to code, and cites them. "Each answer shows exactly which passages it used and why."
Each question costs about US$0.03. Checked on 2026-12-14: for the first question, "Repository only" answers "the results don't state an explicit reason" and describes the code, while "Hybrid" gives the rationale (no second lookup; the cost is that source code sits in the vector database) and cites a Wiki page. Answers take about 6 s and 9 s.
Say plainly where that rationale comes from: the design seed page, which we wrote from reading the code. That is exactly what a Wiki is for (knowledge that is not in the code), but it means the design-question gains depend on what people put in the Wiki.

**5. The measurement (2.5 min), Evaluation screen**
On the Evaluation screen, scroll to **Report** and click the newest button labelled **32 questions · pass**. Do not click the two older buttons: one is a 4-question trial, and the other is a first trial that Voyage's rate limit broke (it shows refusals and a fail). The saved comparison (32 questions, both modes, nothing excluded) shows a side-by-side table:

| Measure | Repository only | With Wiki | Gain |
|---|---|---|---|
| Faithfulness (answer backed by retrieved text) | 0.59 | 0.88 | +0.29 |
| Context recall (retrieved text contains the reference facts) | 0.72 | 0.94 | +0.22 |
| Answer correctness | 0.95 | 1.00 | +0.05 |

Say: "The test passes our pre-set rule: recall up at least 0.05 with the confidence interval above zero, no loss in faithfulness, no extra refusals, and at least 30 questions. The biggest gains are on design and cross-file questions, which is where a plain code search struggles. For simple code lookups there is no difference."

**6. The honest part (45 s)**
- "Answers were already mostly correct without the Wiki (0.95). The Wiki's main benefit is that answers are better grounded and cite more of the right material."
- "The 32 test questions were drafted by us, and by the same author as three Wiki seed pages. A fully independent question set is the next step."
- "The scoring uses an AI judge (Opus), so scores are indicative, not absolute."
- "One small repository (about 350 lines of code). We have not tested at scale."

**7. Close (20 s)**
"Total cost of everything you saw, including building the Wiki and the 32-question test: about US$3.1. Next: our own question set, a larger repository, and an independent review of the judge."

## Numbers to quote (all from the saved run)
- Sources used by hybrid answers: 530 AI-written Wiki passages, 79 seed passages, 694 repository passages.
- Zero abstentions and zero failed pairs in either mode.
- Spend so far: US$3.12 of US$7 (includes setup, the Wiki build, a failed first trial and two judge passes).
