# LLM Wiki + Hybrid RAG (localhost demo)

A multi-agent RAG demo over a code repository: Agent 1 searches the repository, Agent 2 searches an LLM Wiki that Claude writes and you approve.
It measures whether the Wiki helps (`vector_only` vs `hybrid`) and makes every answer explainable.
Clean requirements: `Requirements-Spec.md`. Docs: `docs/PROGRESS.md` (what is done), `docs/UNVERIFIED.md` (what was never run against a real service), `docs/learn/` (one note per milestone),
`docs/design.md`, `docs/context-register.md`, build prompt `llm-wiki-Hyb-RAG.prompt.md`.

## Run it now (no keys, fakes only, nothing leaves the machine)
```
cd backend
copy .env.example .env            # then set APP_ADMIN_PASSWORD and APP_USER_PASSWORD (any values)
uv sync
uv run python scripts/seed_users.py
uv run python -m uvicorn app.api.main:create_app --factory --host 127.0.0.1 --port 8000
# second terminal
cd frontend && npm install && npm run dev        # http://127.0.0.1:3000
```
In this mode the API uses fake adapters (hash-based embeddings, scripted model) and SQLite, so answers are mechanical: it proves the plumbing, not answer quality.
Free checks: `bash check.sh` (ruff, pyright, 146 tests, TypeScript).

## Add your keys and use real providers
1. Create `backend/.env` from `.env.example`. Fill `APP_ANTHROPIC_API_KEY`, `VOYAGE_API_KEY`, `PINECONE_API_KEY`, `SESSION_SECRET` (long random), `APP_ADMIN_PASSWORD`, `APP_USER_PASSWORD`. **Do not** export `ANTHROPIC_API_KEY` in your shell.
2. Set `REPOSITORY_ROOT` to the folder that contains the repositories you want indexed (registration outside it is refused) and `APP_USE_REAL_PROVIDERS=1`.
3. Create a Pinecone index (your account): dimension **1024**, metric cosine, name = `PINECONE_INDEX`. Namespaces are created by the app.
4. `uv pip install anthropic pinecone redis saq` in `backend` (the real adapters import them lazily), then check each adapter against current provider docs: see `docs/UNVERIFIED.md` (Anthropic request shape and effort field, Voyage endpoints, Pinecone calls).
5. Optional PostgreSQL/Redis: set `POSTGRES_PASSWORD`, `docker compose up -d`, point `DATABASE_URL` at `postgresql+asyncpg://app:...@127.0.0.1:5432/app`, run `uv run alembic upgrade head`. Never run on PostgreSQL before: expect to fix small things (UNVERIFIED.md).
6. Run the RAGAS spike first (costs well under US$1): `uv run python scripts/ragas_spike.py`.
7. Before any bulk step (indexing, Wiki build, evaluation, model lint) the app shows an estimate; read it, then confirm.
8. Keep golden files outside anything indexed (the `golden/` folder is excluded by path and content checks).

## License

MIT, see `LICENSE`.
