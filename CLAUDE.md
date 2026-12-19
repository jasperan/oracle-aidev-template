# oracle-aidev-template

GitHub template for AI apps on Oracle 26ai Free: FastAPI, AI Vector Search, RAG, semantic cache.

Test: `uv run pytest tests/`
Lint: `uv run ruff check app/ tests/` and `uv run mypy app/ --ignore-missing-imports`

- Database-backed tests skip themselves without Oracle, so an offline pass does not prove the SQL works on a real database.
- `scripts/init-schema.sql` only runs when the Oracle volume is first created; a schema change also needs a `scripts/migrate-NNN-*.sql` for existing databases.
