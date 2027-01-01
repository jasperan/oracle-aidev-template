# Oracle AI Dev Template

GitHub template for building AI apps on Oracle 26ai Free Database.

[![CI](https://github.com/jasperan/oracle-aidev-template/actions/workflows/ci.yml/badge.svg)](https://github.com/jasperan/oracle-aidev-template/actions/workflows/ci.yml)

Click **"Use this template"** on GitHub to create your own repo from this starter. You get a working FastAPI app, Oracle AI Vector Search, Docker Compose, and a test suite out of the box.

## Quick Start

```bash
# 1. Clone your new repo
git clone https://github.com/YOUR_USER/YOUR_REPO.git
cd YOUR_REPO
cp .env.example .env
# then edit .env and set ORACLE_PWD to a strong password (required)

# 2. Start Oracle 26ai Free
docker compose up -d oracle-db
# First boot takes ~2 minutes while Oracle initializes

# 3. Install deps and run the app (uv recommended)
uv sync --group dev
uv run uvicorn app.main:app --reload

# Or with plain pip:
# pip install -e ".[dev]"
# uvicorn app.main:app --reload
```

The API is live at `http://localhost:8000`. Hit `http://localhost:8000/docs` for the interactive Swagger UI.

## What's Included

- **FastAPI** REST API with health checks, CRUD, search, RAG, and caching endpoints
- **Oracle AI Vector Search** with mock embeddings (swap in Ollama for real ones)
- **RAG pipeline** that retrieves context via vector search and generates answers with an LLM
- **Semantic cache** that skips the LLM when a similar question was already answered
- **Document chunking** with overlap for ingesting large documents
- **Docker Compose** with Oracle 26ai Free, production app, and dev (hot reload) services
- **Automated schema init** on first database boot
- **Pytest suite** with mock and integration tests
- **Ruff + mypy** for linting and type checking
- **Multi-agent support** for AI coding assistants (Claude, Copilot, Codex, Gemini)

## Architecture

```
Client Request
      |
      v
  FastAPI App (app/main.py)
      |
      +-- app/db.py ------------> Oracle 26ai Free (FREEPDB1)
      |                                |
      +-- app/vector_search.py         +-- documents table + VECTOR index
      |     +-- embed() -> Mock/Ollama +-- semantic_cache table + VECTOR index
      |
      +-- app/chunking.py -----> Splits large docs into overlapping chunks
      |
      +-- app/rag.py ----------> Retrieve context + generate answer
      |     +-- cache check -> vector search -> LLM -> cache store
      |
      +-- app/cache.py --------> Semantic similarity cache (skip LLM on repeats)
```

The RAG pipeline checks the semantic cache first. If a similar question was already answered (cosine distance below threshold), it returns the cached response instantly. Otherwise it retrieves context via vector search, generates an answer with an LLM, and stores the result for future queries.

## API Endpoints

| Method | Path | Description |
|--------|------|-------------|
| `GET` | `/` | Health check (returns DB status) |
| `POST` | `/documents` | Insert a document (auto-embeds the content) |
| `POST` | `/documents/ingest` | Ingest a large doc (auto-chunks + embeds each chunk) |
| `GET` | `/documents` | List stored documents |
| `POST` | `/search` | Semantic similarity search |
| `POST` | `/rag` | RAG: retrieve context + generate answer via LLM |
| `GET` | `/cache/stats` | Semantic cache statistics |
| `DELETE` | `/cache` | Invalidate cache entries by similarity |

Full interactive docs at `/docs` (Swagger) or `/redoc`.

## Configuration

Copy `.env.example` to `.env` and adjust as needed. `ORACLE_PWD` is required and has no
shipped default; published ports bind to `127.0.0.1` (`APP_BIND`, `DEV_BIND`, `ORACLE_BIND`)
so the API and listener are not exposed on every host interface:

| Variable | Default | Description |
|----------|---------|-------------|
| `ORACLE_PWD` | *(required)* | Database password — no default is shipped |
| `ORACLE_USER` | `system` | Database user |
| `ORACLE_HOST` | `localhost` | Database host |
| `ORACLE_PORT` | `1521` | Database port |
| `ORACLE_SERVICE` | `FREEPDB1` | PDB service name |
| `APP_PORT` | `8000` | Production app port |
| `DEV_PORT` | `8001` | Dev app port (hot reload) |
| `EMBEDDING_PROVIDER` | `mock` | `mock` or `ollama` |
| `OLLAMA_HOST` | `http://localhost:11434` | Ollama server URL |
| `OLLAMA_MODEL` | `nomic-embed-text` | Ollama embedding model |
| `RAG_PROVIDER` | `mock` | `mock`, `ollama`, or `muse-glimmer` |
| `OLLAMA_CHAT_MODEL` | `qwen3:8b` | LLM for RAG generation |
| `RAG_TOP_K` | `5` | Number of docs to retrieve for context |
| `RAG_USE_CACHE` | `true` | Enable semantic caching |
| `CACHE_SIMILARITY_THRESHOLD` | `0.15` | Cosine distance for cache hits |
| `MUSE_GLIMMER_BASE_URL` | `http://127.0.0.1:8020/v1` | Muse-Glimmer OpenAI-compatible server |
| `MUSE_GLIMMER_MODEL` | `muse-glimmer` | Model name sent to the Muse-Glimmer server |
| `MUSE_GLIMMER_MAX_TOKENS` | `4096` | Answer plus reasoning budget for Muse-Glimmer |

### Optional: Muse-Glimmer

Set `RAG_PROVIDER=muse-glimmer` to generate RAG answers with
[Muse-Glimmer 1.5 30B](https://huggingface.co/oracomputing/Muse-Glimmer-1.5-30B-Ora-1.9bpw-OR).
It is a text-only model that needs its own OpenAI-compatible server (ExLlamaV3 through
TabbyAPI, about 8.7 GB of free GPU memory); it does not run in Ollama or llama.cpp and is
not used for embeddings. Add `--served-model-name muse-glimmer --port 8020 --disable-auth true --max-seq-len 32768` to the model page's
TabbyAPI start command, and keep it on `127.0.0.1`, because it has no login. The client sends `reasoning_effort: "low"`, a 4,096-token
`max_tokens` and a 600-second timeout. Because the model thinks before answering, a
budget too small for its reasoning fails with a clear error instead of returning an
empty answer; raise `MUSE_GLIMMER_MAX_TOKENS` if that happens.

The option is self-contained and can be removed: delete the `MUSE_GLIMMER_*` variables,
`RAGGenerationError`, `_generate_muse_glimmer` and the `muse-glimmer` branches in
`app/rag.py`, the `RAGGenerationError` mapping in `app/main.py`, and
`tests/test_muse_glimmer.py`.

## Development

**Full stack with Docker Compose:**

```bash
docker compose up -d        # All services (DB + app + dev)
docker compose up -d dev    # Dev service only (hot reload on code changes)
```

**Testing:**

```bash
# Mock tests run without a database; DB-backed tests auto-skip when Oracle is unreachable
uv run pytest tests/

# Single mock-only test
uv run pytest tests/test_vector_search.py::test_mock_embedding_deterministic
```

**Linting and type checking:**

```bash
uv run ruff check app/ tests/
uv run mypy app/ --ignore-missing-imports
```

## AI Coding Agent Support

This template ships with config files for 13 AI coding agents. Each tool reads its own instruction file with project structure, run commands, and Oracle SQL conventions.

| Agent | Config File | Format |
|-------|-------------|--------|
| Claude Code | `CLAUDE.md` | Markdown |
| GitHub Copilot | `.github/copilot-instructions.md` | Markdown |
| OpenAI Codex | `AGENTS.md` | Markdown |
| Google Gemini | `GEMINI.md` | Markdown |
| Cursor | `.cursorrules` | Plain text |
| Windsurf / Codeium | `.windsurfrules` | Plain text |
| Cline | `.clinerules` | Plain text |
| OpenCode | `.opencode` | Plain text |
| Amazon Q | `.amazonq/rules.md` | Markdown |
| Augment | `.augment/rules.md` | Markdown |
| Continue | `.continue/rules.md` | Markdown |
| Aider | `.aider.conf.yml` | YAML |
| Serena | `.serena/` (auto-detected) | Project config |

All files contain the same core instructions adapted to each platform's expected format. They cover the project layout, how to start the database, run the server, run tests, and the Oracle-specific SQL patterns this codebase uses.

## License

MIT. See [LICENSE](LICENSE).
