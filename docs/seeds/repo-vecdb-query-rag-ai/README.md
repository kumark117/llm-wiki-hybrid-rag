# repo-vecdb-query-rag-ai (overview)

A small Next.js 16 / React 19 / TypeScript app that answers questions about a GitHub repository. You give it a repository URL, it
clones the repository, splits the source files into chunks, embeds each chunk with OpenAI and stores the vectors in a Pinecone
index. You then ask a question; the app embeds the question, retrieves the 8 nearest chunks and asks an OpenAI chat model to
answer using only that code.

## Parts
- Index endpoint: `POST /api/indexRepo` with `{ "repo": "<git url>" }` (`src/app/api/indexRepo/route.ts`).
- Query endpoint: `POST /api/query` with `{ "question": "..." }` returns `{ "answer": "..." }` (`src/app/api/query/route.ts`).
- Library code in `src/lib`: `repoIndexer.ts`, `chunker.ts`, `embedder.ts`, `pineconeClient.ts`, `ragPipeline.ts`, `openaiClient.ts`, `logger.ts`.
- UI in `src/app`: a home page with a query pane and a log pane (`src/components/QueryPane.tsx`, `LogPane.tsx`) and a
  `how-it-works` page.

## Configuration (environment variables)
`OPENAI_API_KEY`, `PINECONE_API_KEY`, `PINECONE_INDEX_NAME`.

## Run
`npm run dev`, then open http://localhost:3000.
