# ADR-0002: Temporal for all multi-step infrastructure operations

- Status: accepted (implementation in Phase 3)

## Context

Builds, deployments, provisioning, and rollbacks take minutes, call external systems, and must
survive control-plane restarts without duplicating side effects.

## Decision

All such operations are Temporal workflows. HTTP handlers validate, authorize, persist intent,
and start a workflow with a deterministic workflow ID (idempotency). Activities are idempotent
and have explicit timeouts and retry policies. AI agents cannot start workflows directly; they
create proposals that, once approved, start workflows.

## Consequences

- Temporal becomes a required backing service from Phase 3 (added to Docker Compose then).
- Workflow code must be deterministic; side effects live in activities.
- Operators get workflow history for debugging.

## Alternatives considered

- Celery/RQ: simpler, but no durable multi-step state; we would reinvent sagas and timers.
- Postgres-based job queue: fine for single jobs, weak for long multi-step flows with signals
  (approvals).
