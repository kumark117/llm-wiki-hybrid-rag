# repo-vecdb-query-rag-ai (requirements)

What the application is meant to do, as visible in its code.

1. Index a repository from a URL: clone it into `./tmp_repo` (an existing `./tmp_repo` is deleted first), then walk the files.
2. Index only these file types: `.ts`, `.tsx`, `.js`, `.jsx`, `.py`, `.md`. Skip the directories `node_modules`, `.git`, `.next`,
   `dist` and `build`, and skip file names that start with a dot.
3. Skip files whose trimmed text is shorter than 80 characters.
4. Split each file into chunks of 800 characters; drop chunks of 20 characters or fewer after trimming.
5. Embed every chunk with OpenAI `text-embedding-3-small`; refuse empty input.
6. Store each chunk in Pinecone with the id `<repoName>:<file path>:<chunk number>` and metadata `repo`, `file`, `chunk`, `text`.
7. Answer a question by embedding it, querying the top 8 matches with metadata, and asking OpenAI `gpt-4o-mini` to answer using only
   the retrieved code context, briefly.
8. If there are no matches, answer "No relevant code found in the indexed repository."
9. The query endpoint returns HTTP 400 with `{ "error": "Missing question" }` when no question is given.
10. A file that fails is logged and skipped; indexing of the other files continues.

Not present in the code: authentication, citations back to line numbers, incremental re-indexing, tests, rate limiting.
