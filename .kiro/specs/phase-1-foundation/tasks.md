# Phase 1 — Foundation: tasks

- [x] 1. Documentation and steering
  - [x] 1.1 Steering files: product, tech, structure, security, testing
  - [x] 1.2 Product requirements, architecture overview, data model, API contracts
  - [x] 1.3 Threat model, security standards, roadmap, ADRs 0001–0004
  - [x] 1.4 README, CONTRIBUTING, SECURITY, CODE_OF_CONDUCT
  - _Requirements: R1_

- [x] 2. Backend project setup
  - [x] 2.1 `pyproject.toml` with uv, ruff, mypy strict, pytest, import-linter; `uv.lock`
  - [x] 2.2 Settings with production validation and secret masking — _R2_
  - [x] 2.3 structlog logging with redaction — _R6_

- [x] 3. HTTP foundations
  - [x] 3.1 Problem details model and exception handlers — _R3.3_
  - [x] 3.2 RequestContext middleware (request ID, access log, 500 conversion) — _R3.2, R6.1_
  - [x] 3.3 TrustedHost and BodySizeLimit middleware — _R3.5, R3.6_
  - [x] 3.4 SecurityHeaders middleware and CORS wiring — _R3.4, R3.7_
  - [x] 3.5 App factory, lifespan, OpenAPI exposure rules — _R3.1, R3.8, R5.1_

- [x] 4. Data layer and system module
  - [x] 4.1 Async engine/session factory, Redis client — _R5.1_
  - [x] 4.2 Alembic async configuration — _R5.2, R5.3_
  - [x] 4.3 `/healthz`, `/readyz`, `/api/v1/system/info` — _R4_

- [x] 5. Backend tests
  - [x] 5.1 Unit tests for config, logging, middleware, errors, readiness
  - [x] 5.2 Integration tests against real Postgres and Redis, including Alembic upgrade

- [x] 6. Web foundation
  - [x] 6.1 Next.js + TypeScript strict + Tailwind + shadcn/ui scaffold — _R7.1_
  - [x] 6.2 zod-validated API client with tests — _R7.2_
  - [x] 6.3 Home page with honest roadmap; status page — _R7.3, R7.4_
  - [x] 6.4 Security headers and nonce-based CSP — _R7.5_

- [x] 7. Packaging and CI
  - [x] 7.1 API and web Dockerfiles (multi-stage, non-root) — _R8.1_
  - [x] 7.2 Docker Compose with Postgres, Valkey, migrate, API, web — _R8.2_
  - [x] 7.3 GitHub Actions CI and Dependabot — _R8.3_
  - [x] 7.4 Makefile targets — _R1.2, R1.3_

## Verification notes

- Backend: 51 tests (48 unit, 3 integration) pass against real PostgreSQL 16 and Redis 6.2;
  95% line coverage. Ruff, mypy strict, and import-linter are clean. `pip-audit` reports no
  known vulnerabilities.
- Manual smoke test with uvicorn in production mode: `/healthz`, `/readyz` (200 with live
  services), problem responses for 404 and untrusted hosts, OpenAPI hidden, HSTS present, JSON logs.
  Startup with the default secret key in production fails with a message naming the setting.
- Web: 9 vitest tests pass; ESLint, `tsc`, and `next build` succeed; `pnpm audit` is clean.
  Against a live API, `/status` renders real readiness data, and every `<script>` carries the
  per-request CSP nonce. With the API stopped, `/status` shows the "Unreachable" state.
- Docker was not available where this phase was developed, so the Dockerfiles and Compose stack
  were not built or run locally. The CI `images` job builds both images, checks they run as
  non-root, and smoke-tests the full Compose stack on every pull request.
