# ADR-0001: Modular monolith with separate worker entry point

- Status: accepted
- Date: Phase 1

## Context

Nimbora must be easy to self-host and easy for contributors to understand, while still allowing
long-running operations (builds, provisioning) to scale independently of HTTP traffic.

## Decision

- One Python package (`nimbora`) organized into domain modules with import boundaries enforced
  by `import-linter`.
- Two entry points from the same codebase: `api` (FastAPI/uvicorn) and `worker` (Temporal worker,
  from Phase 3).
- Untrusted execution (builds, OpenTofu) happens in separate ephemeral runner containers, which is
  a security boundary rather than a microservice split.

## Consequences

- Simple deployment (a handful of containers), one migration history, one test suite.
- Module boundaries need discipline; CI fails on boundary violations.
- Extracting a module into a service later is possible because modules communicate via service
  interfaces, not shared tables.
