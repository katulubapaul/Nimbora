---
inclusion: always
---

# Testing and definition of done

A task is done only when:

1. Code, tests, and docs are updated together.
2. `make check` passes (lint, types, import boundaries, unit + integration tests, web build).
3. Behavior was verified against real dependencies (Postgres, Redis) where the code touches them.
   Do not mock the database in integration tests.
4. Security-relevant paths have negative tests (unauthenticated, wrong org, wrong role, invalid input).
5. No feature is described as working unless a test demonstrates it.

## Backend

- `tests/unit`: pure logic, no network or DB. Fast.
- `tests/integration`: real Postgres and Redis via `NIMBORA_TEST_DATABASE_URL` / `NIMBORA_TEST_REDIS_URL`
  (dedicated variables so tests never touch a database configured for real use).
  Skipped (with an explicit reason) when they are not configured; CI always configures them.
- Use `httpx.AsyncClient` with `ASGITransport` for API tests.

## Frontend

- `vitest` for logic (API client, schema parsing). Type-check with `tsc --noEmit`. `next build`
  must succeed.
