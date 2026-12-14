# repo-vecdb-query-rag-ai (design decisions)

## Pipeline
Clone (simple-git) -> walk -> read -> chunk (fixed 800 characters) -> embed (OpenAI) -> upsert to Pinecone -> at question time
embed the question -> top-8 similarity search -> prompt -> chat completion.

## Decisions visible in the code
- **Plain vector retrieval only.** There is no keyword search and no reranker.
- **Fixed-size chunks.** `chunkText` slices every 800 characters with no overlap and no respect for function or line boundaries, so a
  chunk can start or end in the middle of a statement.
- **Chunk text stored in Pinecone metadata.** The retrieved `metadata.text` is put straight into the prompt, so no second lookup is
  needed. The cost is that source code is stored in the vector database.
- **One embedding call per chunk**, made sequentially in a loop (no batching), and one `upsert` call per file.
- **Stable ids** `repo:file:chunkIndex` mean re-indexing the same repository overwrites the same vectors, but chunks of files that
  were deleted or shortened are not removed.
- **No namespace per repository.** All repositories share the index and namespace; the `repo` metadata field records the origin, but
  the query does not filter on it, so answers can mix repositories.
- **Prompt:** the system message is "You are a helpful code assistant."; the user message lists `FILE:` and `CODE:` blocks
  separated by dashes, then the question, and asks for a brief answer using only that context. An earlier version that joined only the
  text (no file names) is left as a comment in `ragPipeline.ts`.
- **Node runtime** for both API routes (`export const runtime = "nodejs"`), because cloning and file access need Node.
- **Logging** is `console.log` plus a small logger and a log pane in the UI.
