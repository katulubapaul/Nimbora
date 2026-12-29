# Nimbora API

FastAPI modular monolith. See `docs/architecture/overview.md` and `.kiro/steering/structure.md`.

```bash
uv sync                                   # install deps (Python 3.13)
uv run uvicorn nimbora.main:create_app --factory --reload
uv run alembic upgrade head               # apply migrations
uv run pytest                             # unit tests (+ integration if DB/Redis configured)
uv run ruff check . && uv run ruff format --check .
uv run mypy
uv run lint-imports
```

Integration tests need `NIMBORA_TEST_DATABASE_URL` and `NIMBORA_TEST_REDIS_URL`, for example:

```bash
export NIMBORA_TEST_DATABASE_URL=postgresql+asyncpg://nimbora:nimbora@localhost:5432/nimbora_test
export NIMBORA_TEST_REDIS_URL=redis://localhost:6379/15
```

Start them with `docker compose -f ../../deploy/compose/docker-compose.yml up -d postgres valkey`.
