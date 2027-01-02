# Local development

## Prerequisites

- [uv](https://docs.astral.sh/uv/) (installs Python 3.13 for you)
- Node.js 22+ and pnpm (the version is pinned in `apps/web/package.json` → `packageManager`)
- Docker with Compose v2, for Postgres and Valkey (or your own Postgres 16+ and Redis 7+/Valkey 8)

## First run

```bash
make setup                      # uv sync + pnpm install
cp deploy/compose/.env.example deploy/compose/.env   # set every password and secret
make services                   # start Postgres + Valkey on 127.0.0.1
```

Run migrations as the database owner. They grant the least-privilege `nimbora_app` role (created
by `deploy/compose/postgres-init/` on first start) what it needs:

```bash
cd apps/api
NIMBORA_DATABASE_URL=postgresql+asyncpg://nimbora:<POSTGRES_PASSWORD>@localhost:5432/nimbora \
NIMBORA_DATABASE_APP_ROLE=nimbora_app uv run alembic upgrade head
```

Create `apps/api/.env` (git-ignored) so the API connects as the app role. Row-level security
does not apply to superusers, so do not run the API as `nimbora`:

```bash
NIMBORA_DATABASE_URL=postgresql+asyncpg://nimbora_app:<NIMBORA_APP_DB_PASSWORD>@localhost:5432/nimbora
NIMBORA_REDIS_URL=redis://localhost:6379/0
```

Start Temporal (`docker compose -f deploy/compose/docker-compose.yml up -d temporal`, or
`temporal server start-dev` from the Temporal CLI), add `NIMBORA_TEMPORAL_ADDRESS=localhost:7233`
to `apps/api/.env`, then run the API, worker, and web app in three terminals:

```bash
cd apps/api && uv run uvicorn nimbora.main:create_app --factory --reload
cd apps/api && uv run python -m nimbora.worker
cd apps/web && NIMBORA_API_URL=http://localhost:8000 pnpm dev
```

GitHub is optional; see [docs/integrations/github-app.md](../integrations/github-app.md).

Open <http://localhost:3000> and create an account.

## Tests

```bash
make check
```

Integration tests run only when both variables are set (CI always sets them). They also start a
Temporal dev server (downloaded automatically; set `NIMBORA_TEST_TEMPORAL_CLI` to use a local
`temporal` binary), a simulated GitHub on 127.0.0.1, and for deployments a real Caddy binary
(`caddy` on `PATH` or `NIMBORA_TEST_CADDY`) with a simulated Docker Engine API. Real Docker is
exercised by the Compose smoke test in CI. Infrastructure tests run the real OpenTofu binary
against moto: set `NIMBORA_TEST_TOFU` (path to `tofu`) and `NIMBORA_TEST_TOFU_MIRROR` (a mirror
made with `tofu providers mirror` in the module directory); optionally
`NIMBORA_TEST_TOFU_PLUGIN_CACHE` to avoid unpacking the provider for every test. ECS deployment
tests also need `NIMBORA_TEST_REGISTRY` (the `registry` binary from distribution 3.1.5). The database URL
must be a superuser or owner: the suite creates a throwaway database, migrates it, and runs the
API as a separate `NOSUPERUSER NOBYPASSRLS` role so row-level security is actually tested.

```bash
# Use a separate database: the migration test creates and drops temporary databases.
export NIMBORA_TEST_DATABASE_URL=postgresql+asyncpg://nimbora:<pw>@localhost:5432/nimbora_test
export NIMBORA_TEST_REDIS_URL=redis://localhost:6379/15
make test-api
```

Create the test database once with
`docker compose -f deploy/compose/docker-compose.yml exec postgres createdb -U nimbora nimbora_test`.

## CLI

The `nimbora` CLI lives in `apps/cli` (see its README). To try it against a local stack:

```bash
uv tool install ./apps/cli
nimbora login --url http://localhost:8000 --org acme    # paste a token from Organization → API tokens
nimbora status web production
```

Its tests: `cd apps/cli && uv run pytest`; `apps/api/tests/integration/test_cli.py` drives it
against the real API. After changing the API, regenerate the published OpenAPI document with
`cd apps/api && uv run python scripts/export_openapi.py` (a unit test fails when it is stale).

## Operating an instance

Keys, backups, restores, upgrades, and password resets: [../operations.md](../operations.md).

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
| `DATABASE_CONNECT_TIMEOUT_SECONDS` | `10` | Opening a connection (the readiness probe keeps its own shorter timeout). |
| `DATABASE_APP_ROLE` | unset | Migrations only: role to grant least privilege to. |
| `REDIS_URL` | `redis://localhost:6379/0` | `redis://`, `rediss://`, or `unix://`. Auth endpoints return `503` if it is down. |
| `TEMPORAL_ADDRESS` / `TEMPORAL_NAMESPACE` / `TEMPORAL_TASK_QUEUE` | unset / `default` / `nimbora` | Unset: detection answers `503`. |
| `ARTIFACTS_DIR` | `var/artifacts` (`/app/var/artifacts` in the image) | Shared by API and worker. |
| `UPLOAD_MAX_BYTES` / `SNAPSHOT_MAX_BYTES` / `WEBHOOK_MAX_BYTES` | 50 MiB / 100 MiB / 25 MiB | |
| `BUILDKIT_ADDR` | unset | `tcp://buildkit:1234` in Compose. Unset: builds answer `503`. |
| `REGISTRY` / `REGISTRY_PREFIX` / `REGISTRY_INSECURE` | `registry:5000` / `nimbora` / `false` | Images are `<registry>/<prefix>/<org_id>/<project_id>:<build_id>`. |
| `REGISTRY_USERNAME` / `REGISTRY_PASSWORD` | unset | Written to a 0600 Docker config for each build; never on the command line. |
| `BUILD_TIMEOUT_SECONDS` / `BUILD_LOG_MAX_BYTES` / `BUILD_CONTEXT_MAX_BYTES` | 1800 / 5 MiB / 500 MiB | |
| `BUILDS_PER_ORG_LIMIT` | `2` | Queued plus running builds per organization. |
| `SECRETS_KEY` | unset | API and worker. 32 random bytes, base64 (`openssl rand -base64 32`). Encrypts secret variables. Unset: plain variables only; setting secrets answers `503`. Back it up: without it stored secrets cannot be decrypted. |
| `LOGS_MAX_BYTES` / `OBSERVABILITY_READS_PER_MINUTE` | 256 KiB / `30` | Per log read; reads of logs and metrics per user and organization. |
| `AI_PROVIDER` | `none` | API and worker. `bedrock` (with `AI_BEDROCK_MODEL_ID`, `AI_BEDROCK_REGION`; the worker's AWS credentials need `bedrock:InvokeModel` and model access) or `openai` (`AI_OPENAI_BASE_URL` (https in production), `AI_OPENAI_API_KEY`, `AI_OPENAI_MODEL`). |
| `AI_EXPLANATIONS_PER_HOUR` / `AI_TIMEOUT_SECONDS` | `20` / `60` | Per organization; per model call. |
| `AI_ASSISTANT_TURNS_PER_HOUR` | `30` | Assistant questions per organization (each up to 6 model calls). |
| `AI_ORG_ENDPOINTS_ENABLED` | `false` | Let organizations use their own OpenAI-compatible endpoint (public HTTPS only). Needs `SECRETS_KEY`. |
| `AI_ORG_ENDPOINTS_ALLOW_PRIVATE_NETWORKS` / `AI_ORG_ENDPOINTS_CA_BUNDLE` | `false` / unset | Also allow private addresses and plain http (models on your network); extra CA for those endpoints. |
| `COST_REFRESH_INTERVAL_HOURS` | `24` | Worker. Reads Cost Explorer for every connection with stacks (about $0.01 per request); 0 turns it off. |
| `TRIVY_PATH` / `TRIVY_CACHE_DIR` | unset (`/usr/local/bin/trivy` in the worker image) / `var/trivy` | Worker. Image scanning; unset path: off. The vulnerability database (about 1 GB) lives in the cache. |
| `TRIVY_SKIP_DB_UPDATE` / `TRIVY_DB_REPOSITORY` / `TRIVY_TIMEOUT_SECONDS` | `false` / unset / `600` | Offline installs that update the database themselves; a mirror of the database. |
| `IMAGE_RESCAN_INTERVAL_HOURS` | `24` | Worker. Rescans live releases (0 turns it off). |
| `ALERT_CHECK_INTERVAL_MINUTES` | `1` | Worker. How often alert rules are evaluated (0 turns checks off). |
| `SMTP_HOST` / `SMTP_PORT` / `SMTP_SECURITY` / `SMTP_USERNAME` / `SMTP_PASSWORD` / `SMTP_FROM` | unset / `587` / `starttls` / unset | API and worker. Alert email; unset host or from: email channels are off. `SMTP_SECURITY=none` is refused in production. `SMTP_CA_BUNDLE` adds a CA. |
| `WEBHOOK_ALLOW_PRIVATE_NETWORKS` / `WEBHOOK_CA_BUNDLE` | `false` / unset | Worker. Allow webhooks to private addresses and plain HTTP (self-hosted receivers only); extra CA for receivers. |
| `CERTIFICATE_POLL_SECONDS` | `60` | Worker. How often it asks ACM whether a custom domain's certificate is issued. |
| `DEPLOY_AGENT_URL` / `DEPLOY_AGENT_TOKEN` | unset | Worker → agent. Token ≥ 32 random characters, shared with the agent. Unset: deployments answer `503`. |
| `APPS_DOMAIN` / `APPS_URL_SCHEME` / `APPS_URL_PORT` | `apps.localhost` / `http` / `8080` | Apps are at `<scheme>://<env>.<project>.<org>.<domain>:<port>`. |
| `AGENT_LISTEN_HOST` | `127.0.0.1` | Agent only. Its address on the worker network (`172.29.0.10` in Compose). |
| `AGENT_DOCKER_SOCKET` / `AGENT_PULL_REGISTRY` | `/var/run/docker.sock` / unset | Agent only. Pull through `127.0.0.1:5000` when the registry is published on the host. |
| `AGENT_CADDY_ADMIN_URL` / `AGENT_HEALTH_TIMEOUT_SECONDS` | `http://caddy:2019` / `90` | Agent only. A new release must answer HTTP within the timeout. |
| `APP_MEMORY_MB` / `APP_CPUS` / `APP_PIDS_LIMIT` | `512` / `1` / `512` | Agent only. Limits for each deployed app container. |
| `GITHUB_*` | unset | See the GitHub App guide. All six required values must be set. |
| `AWS_PRINCIPAL_ARN` / `AWS_STS_REGION` / `AWS_ENDPOINT_URL` | unset / `us-east-1` / unset | Nimbora's own AWS role or user (trusted by customer roles). Unset: AWS is off. The endpoint override (all AWS services) is for emulators and must use `https://` in production. Worker AWS credentials come from the standard AWS chain; see `docs/integrations/aws.md`. |
| `TOFU_PATH` / `TOFU_MIRROR_DIR` / `TOFU_PLUGIN_CACHE_DIR` / `INFRA_WORK_DIR` | `tofu` / `/opt/nimbora/tofu-mirror` / `var/tofu-plugin-cache` / `var/infra-work` | Worker only; set in the worker image. The mirror is made with `tofu providers mirror` from `src/nimbora/modules/infra/tofu_modules/aws_network`. |
| `INFRA_TIMEOUT_SECONDS` / `INFRA_LOG_MAX_BYTES` | `1800` / 1 MiB | Per OpenTofu run. |
| `ECS_ROLLOUT_TIMEOUT_SECONDS` / `ECS_POLL_SECONDS` / `IMAGE_COPY_MAX_BYTES` | `1200` / `10` / 10 GiB | Worker only. How long a deployment waits for ECS, and the largest image it copies to ECR. |
| `AWS_CA_BUNDLE` | unset | CA bundle for AWS endpoints with a private CA (VPC endpoints, emulators); used by boto3 and OpenTofu. |
| `DRIFT_CHECK_INTERVAL_HOURS` | `24` | Worker only. How often every stack is compared with AWS; `0` turns the schedule off. |
| `PUBLIC_WEB_URL` | unset (`http://localhost:3000` in Compose) | Web app URL for GitHub sign-in redirects; `https://` in production. Unset: GitHub sign-in is off. |
| `SIGNUP_ENABLED` | `true` | When `false`, only the first user or invited people can sign up. |
| `SESSION_IDLE_DAYS` / `SESSION_ABSOLUTE_DAYS` | `7` / `30` | |
| `TRUSTED_HOSTS` | `localhost,127.0.0.1` | Exact names or `*.example.com`. `*` is rejected in production. |
| `CORS_ORIGINS` | empty (CORS off) | Exact origins, e.g. `https://nimbora.example.com`. |
| `MAX_REQUEST_BODY_BYTES` | `1048576` | Larger bodies get `413`. |
| `READINESS_TIMEOUT_SECONDS` | `2.0` | Per dependency check. |
| `EXPOSE_OPENAPI` | on, off in production | Serves `/api/v1/openapi.json` and `/api/v1/docs`. |
| `LOG_LEVEL` / `LOG_FORMAT` | `INFO` / `console` (`json` in production) | |

Uvicorn reads `FORWARDED_ALLOW_IPS` (default `127.0.0.1` in the image): the peers allowed to set
`X-Forwarded-For`. Set it to your web tier / reverse proxy addresses so per-IP rate limits see
real clients.

Web: `NIMBORA_API_URL` (server-side only), default `http://localhost:8000`.
`NIMBORA_COOKIE_SECURE` (default `true` in production builds) controls the session cookie's
`Secure` flag; set `false` only when serving over plain HTTP on a non-localhost address.
