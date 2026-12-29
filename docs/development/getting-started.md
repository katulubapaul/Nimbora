# Local development

## Prerequisites

- [uv](https://docs.astral.sh/uv/) (installs Python 3.13 for you)
- Node.js 22+ and pnpm (the version is pinned in `apps/web/package.json` → `packageManager`)
- Docker with Compose v2, for Postgres and Valkey (or your own Postgres 16+ and Redis 7+/Valkey 8)

## First run

```bash
make setup                      # uv sync + pnpm install
cp deploy/compose/.env.example deploy/compose/.env   # set POSTGRES_PASSWORD and NIMBORA_SECRET_KEY
make services                   # start Postgres + Valkey on 127.0.0.1
```

Create `apps/api/.env` (git-ignored) so the API can reach them:

```bash
NIMBORA_DATABASE_URL=postgresql+asyncpg://nimbora:<POSTGRES_PASSWORD>@localhost:5432/nimbora
NIMBORA_REDIS_URL=redis://localhost:6379/0
```

Run the API and web app in two terminals:

```bash
cd apps/api && uv run alembic upgrade head && uv run uvicorn nimbora.main:create_app --factory --reload
cd apps/web && NIMBORA_API_URL=http://localhost:8000 pnpm dev
```

Open <http://localhost:3000/status>.

## Tests

```bash
make check
```

Integration tests run only when both variables are set (CI always sets them):

```bash
# Use a separate database: the migration test creates and drops temporary databases.
export NIMBORA_TEST_DATABASE_URL=postgresql+asyncpg://nimbora:<pw>@localhost:5432/nimbora_test
export NIMBORA_TEST_REDIS_URL=redis://localhost:6379/15
make test-api
```

Create the test database once with
`docker compose -f deploy/compose/docker-compose.yml exec postgres createdb -U nimbora nimbora_test`.

## Configuration reference (API)

All settings are environment variables prefixed with `NIMBORA_`. Lists are comma-separated.

| Variable | Default | Notes |
|---|---|---|
| `ENVIRONMENT` | `development` | `development`, `test`, `production`. Production enforces secure settings. |
| `DEBUG` | `false` | Must be false in production. |
| `SECRET_KEY` | dev placeholder | ≥ 32 random characters in production. |
| `DATABASE_URL` | `postgresql+asyncpg://nimbora:nimbora@localhost:5432/nimbora` | Must use `postgresql+asyncpg://`. |
| `DATABASE_POOL_SIZE` / `DATABASE_MAX_OVERFLOW` | `10` / `10` | |
| `DATABASE_STATEMENT_TIMEOUT_MS` | `30000` | Applied per connection. |
| `REDIS_URL` | `redis://localhost:6379/0` | `redis://`, `rediss://`, or `unix://`. |
| `TRUSTED_HOSTS` | `localhost,127.0.0.1` | Exact names or `*.example.com`. `*` is rejected in production. |
| `CORS_ORIGINS` | empty (CORS off) | Exact origins, e.g. `https://nimbora.example.com`. |
| `MAX_REQUEST_BODY_BYTES` | `1048576` | Larger bodies get `413`. |
| `READINESS_TIMEOUT_SECONDS` | `2.0` | Per dependency check. |
| `EXPOSE_OPENAPI` | on, off in production | Serves `/api/v1/openapi.json` and `/api/v1/docs`. |
| `LOG_LEVEL` / `LOG_FORMAT` | `INFO` / `console` (`json` in production) | |

Web: `NIMBORA_API_URL` (server-side only), default `http://localhost:8000`.
