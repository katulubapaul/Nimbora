# Phase 1 — Foundation: requirements

## Introduction

Establish the repository, documentation, tooling, and runtime skeleton every later phase builds
on. Phase 1 delivers no end-user features beyond a system status view; it delivers a secure,
tested, observable base with clear module boundaries.

Out of scope: authentication, tenancy, domain tables, Temporal, builds, cloud providers, AI.

## Requirements

### R1 — Repository and contributor experience

**User story:** As a contributor, I want a clear layout and one command to verify my changes, so
that I can contribute without tribal knowledge.

1. THE repository SHALL contain `apps/api`, `apps/web`, `deploy/compose`, `docs`, and `.kiro`.
2. THE repository SHALL provide `README.md`, `CONTRIBUTING.md`, `SECURITY.md`,
   `CODE_OF_CONDUCT.md`, and a `Makefile` with `setup`, `lint`, `typecheck`, `test`, `check` targets.
3. WHEN a contributor runs `make check`, THE tooling SHALL run lint, type checks, import-boundary
   checks, backend tests, frontend tests, and the frontend production build.

### R2 — Configuration safety

**User story:** As a self-hosting operator, I want Nimbora to refuse insecure production
configuration, so that I cannot accidentally expose an unsafe instance.

1. THE API SHALL load configuration from `NIMBORA_*` environment variables (and an optional `.env`
   file in development).
2. WHEN `NIMBORA_ENVIRONMENT=production` AND any of the following hold, THE API SHALL fail to start
   with a message naming the offending settings (without printing secret values):
   secret key shorter than 32 characters or equal to the development default; debug enabled;
   `*` in CORS origins; `*` in trusted hosts.
3. Secret-bearing settings (secret key, database URL, Redis URL) SHALL NOT appear in `repr()` or logs.

### R3 — HTTP foundations

**User story:** As an API consumer, I want consistent, safe responses, so that clients can handle
errors uniformly and operators can trace requests.

1. THE API SHALL serve versioned routes under `/api/v1`.
2. WHEN a request includes a valid `X-Request-ID` (1–128 chars, `[A-Za-z0-9._-]`), THE API SHALL
   reuse it; OTHERWISE it SHALL generate a new one. THE API SHALL return it in `X-Request-ID`.
3. WHEN any error occurs (404, 405, validation, unhandled exception), THE API SHALL respond with
   `application/problem+json` containing `type`, `title`, `status`, `instance`, and `request_id`,
   and SHALL NOT include stack traces or exception messages for unhandled errors.
4. THE API SHALL set the security headers listed in `docs/security/security-standards.md` §5 on
   every response, plus HSTS in production.
5. WHEN a request body exceeds `NIMBORA_MAX_REQUEST_BODY_BYTES` (default 1 MiB), THE API SHALL
   respond `413` without reading the full body.
6. WHEN the `Host` header is not in `NIMBORA_TRUSTED_HOSTS`, THE API SHALL respond `400`.
7. THE API SHALL apply CORS only for origins in `NIMBORA_CORS_ORIGINS`.
8. IN production, THE API SHALL NOT expose OpenAPI/docs unless `NIMBORA_EXPOSE_OPENAPI=true`.

### R4 — Health and readiness

**User story:** As an operator, I want liveness and readiness endpoints, so that orchestrators
can restart or route around unhealthy instances.

1. `GET /healthz` SHALL return `200 {"status":"ok"}` without contacting dependencies.
2. `GET /readyz` SHALL check Postgres (`SELECT 1`) and Redis (`PING`) concurrently, each with a
   timeout (default 2 s), and return `200` when all pass, `503` otherwise.
3. The readiness body SHALL include per-check `status` and `latency_ms` and SHALL NOT include
   error messages, hostnames, or credentials.
4. `GET /api/v1/system/info` SHALL return name, version, and API version.

### R5 — Data layer foundation

**User story:** As a backend developer, I want database and migration tooling ready, so that
Phase 2 can add tables with reviewed migrations.

1. THE API SHALL create one async SQLAlchemy engine and one Redis client per process, opened at
   startup and closed at shutdown.
2. Alembic SHALL be configured for async Postgres, read the URL from settings, and use a naming
   convention for constraints.
3. `alembic upgrade head` SHALL succeed against an empty database.

### R6 — Logging

1. THE API SHALL emit structured logs (JSON in production, console in development) that include
   the request ID, method, path, status, and duration for each request.
2. THE logging pipeline SHALL redact values for keys matching sensitive names (password, secret,
   token, authorization, cookie, api_key, private_key, credential).

### R7 — Web foundation

**User story:** As a user, I want to open Nimbora and see whether the platform is healthy, and
see honestly what is and is not available yet.

1. THE web app SHALL use Next.js App Router, TypeScript strict, Tailwind CSS, and shadcn/ui.
2. THE web app SHALL provide a typed API client that validates responses with zod and treats
   invalid responses as errors.
3. THE web app SHALL show a status page that renders the API readiness result server-side and
   shows a clear error state when the API is unreachable.
4. THE home page SHALL describe the roadmap without presenting unbuilt features as usable.
5. THE web app SHALL send security headers (CSP, frame-ancestors none, nosniff, referrer policy).

### R8 — Packaging and CI

1. Dockerfiles for API and web SHALL use multi-stage builds and run as a non-root user.
2. `deploy/compose/docker-compose.yml` SHALL start Postgres, Redis, API (running migrations
   first), and web, with health checks.
3. CI SHALL run on pull requests: backend lint/types/boundaries/tests (with Postgres and Redis
   services), dependency audit, web lint/types/tests/build.
