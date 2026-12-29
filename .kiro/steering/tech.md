---
inclusion: always
---

# Technology standards

## Backend (`apps/api`)

- Python 3.13, managed with `uv` (`uv sync`, `uv run`). Lockfile `uv.lock` is committed.
- FastAPI + Pydantic v2 for HTTP. Async everywhere on request paths.
- SQLAlchemy 2.x async ORM with `asyncpg`; Alembic for migrations. Every schema change is a
  migration, reviewed, reversible where practical.
- Redis protocol for caching, rate limiting, and short-lived coordination (Valkey by default in
  Compose). Never the source of truth.
- Temporal for any multi-step or long-running operation (builds, deploys, provisioning,
  rollbacks, source analysis). HTTP handlers start workflows; they do not do that work inline.
  Workflow modules import only the standard library, `temporalio`, and `workflow_types`
  (enforced by import-linter). Activities are idempotent, open their own transaction, and set
  the RLS tenant. User-safe failures raise `ApplicationError(type="UserFacingError")`.
- Repository content is untrusted. Never extract it to disk or execute it on Nimbora hosts;
  read it through `nimbora.modules.sources.archive`. Execution (builds) happens only in
  isolated runners (Phase 3b).
- Builds: generated Dockerfiles may contain spec values only as JSON strings in exec form,
  validated version tags, or integers. `buildctl` runs with a fixed argv and a minimal
  environment; credentials go in a private DOCKER_CONFIG. Real-BuildKit tests live in
  `tests/buildkit` and run in CI (`builds-e2e`).
- Pydantic regex patterns use Rust regex (no lookaround). Use validator functions
  (`nimbora.core.paths`) for paths and git refs.
- OpenTofu for infrastructure provisioning, executed only inside Temporal activities in an
  isolated runner.
- Logging: `structlog` JSON logs. Never log secrets, tokens, credentials, or full request bodies.
- Lint/format: `ruff`. Types: `mypy --strict`. Module boundaries: `import-linter`.

## Frontend (`apps/web`)

- Next.js (App Router), React, TypeScript (strict), Tailwind CSS, shadcn/ui.
- pnpm. Lockfile committed.
- Validate every API response with `zod` at the boundary. No `any`.
- Server components by default; client components only for interactivity.
- The browser talks only to the Nimbora API. No cloud SDKs or provider credentials in the browser.
- Next.js 16 conventions differ from older versions (e.g. `src/proxy.ts` replaces middleware).
  Check the docs bundled in `apps/web/node_modules/next/dist/docs/` before using an API.
- CSP is nonce-based (`src/proxy.ts`), so pages render per request. Do not add inline scripts
  or third-party script/style origins without updating the CSP and its tests.

## AI (Phase 6)

- LangGraph for agent orchestration; a `ModelProvider` abstraction (Bedrock first).
- Agents only use registered tools that map to API operations under the caller's permissions.

## Observability

- OpenTelemetry for traces/metrics, Prometheus, Grafana, Loki. Health endpoints:
  `/healthz` (liveness, no dependencies) and `/readyz` (dependencies).

## Dependencies

- Prefer the standard library and existing dependencies. Adding a dependency requires a reason
  in the PR description. Pin via lockfiles; CI runs dependency audits.
