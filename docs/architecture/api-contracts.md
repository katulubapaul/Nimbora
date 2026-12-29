# API contracts

Status: draft v0.1. The generated OpenAPI document (`GET /api/v1/openapi.json`) is the source of
truth for implemented endpoints. This document defines conventions and the planned surface.

## Conventions

- Base path: `/api/v1`. Breaking changes require `/api/v2`.
- Content type: `application/json`; errors use `application/problem+json` (RFC 9457).
- Authentication (Phase 2+): session cookie for the web app, `Authorization: Bearer <token>`
  for CLI and automation. Cookie-authenticated mutating requests require a CSRF token header.
- Tenancy in the path: `/api/v1/orgs/{org_slug}/...`. Org membership is checked before anything else.
  Non-members get `404`.
- Pagination: cursor-based. `?limit=` (default 50, max 200) and `?cursor=`. Response:
  `{ "items": [...], "next_cursor": "..." | null }`.
- Idempotency: `POST` endpoints that start workflows accept `Idempotency-Key`; replays within
  24 h return the original response.
- Long-running operations return `202 Accepted` with an operation resource
  (`{ "id", "status", "links": { "self" } }`).
- Request ID: clients may send `X-Request-ID` (validated: 1–128 chars of `[A-Za-z0-9._-]`);
  otherwise the server generates one. Always echoed in the response.
- Timestamps: RFC 3339 UTC. IDs: UUID strings.

## Error format

```json
{
  "type": "urn:nimbora:problem:validation-error",
  "title": "Request validation failed",
  "status": 422,
  "detail": "One or more fields are invalid.",
  "instance": "/api/v1/orgs/acme/projects",
  "request_id": "01J...",
  "errors": [{ "loc": ["body", "name"], "msg": "Field required", "type": "missing" }]
}
```

Problem `type` values are stable URNs of the form `urn:nimbora:problem:<code>` (codes: `not-found`, `validation-error`, `unauthorized`,
`forbidden`, `conflict`, `rate-limited`, `internal-error`, `service-unavailable`, `not-implemented`).

## Phase 1 (implemented)

| Method | Path | Auth | Description |
|---|---|---|---|
| GET | `/healthz` | none | Liveness. `200 {"status":"ok"}`. No dependency checks. |
| GET | `/readyz` | none | Readiness. `200` when Postgres and Redis respond, else `503`. Body lists per-check status and latency; no error details. |
| GET | `/api/v1/system/info` | none | `{"name":"nimbora","version":"…","api_version":"v1"}` |
| GET | `/api/v1/openapi.json` | none* | OpenAPI document. *Disabled in production unless `NIMBORA_EXPOSE_OPENAPI=true`. |

Readiness response:

```json
{
  "status": "ok" | "degraded",
  "checks": {
    "database": { "status": "ok" | "error", "latency_ms": 1.7 },
    "redis":    { "status": "ok" | "error", "latency_ms": 0.4 }
  }
}
```

## Planned surface

### Phase 2 — identity, orgs, projects, environments
```
POST   /api/v1/auth/signup | /auth/login | /auth/logout
GET    /api/v1/auth/oidc/{provider}/start      GET /auth/oidc/{provider}/callback
GET    /api/v1/me                              PATCH /me  (display_name, ui_mode)
GET    /api/v1/orgs                            POST /orgs
GET    /api/v1/orgs/{org}                      PATCH /orgs/{org}
GET    /api/v1/orgs/{org}/members              POST/PATCH/DELETE /orgs/{org}/members/{user_id}
GET    /api/v1/orgs/{org}/tokens               POST /tokens   DELETE /tokens/{id}
GET    /api/v1/orgs/{org}/projects             POST /projects
GET    /api/v1/orgs/{org}/projects/{project}   PATCH / DELETE
GET    /api/v1/orgs/{org}/projects/{project}/environments   POST ...
GET    /api/v1/orgs/{org}/audit-events
```

### Phase 3 — sources, detection, builds, deployments
```
POST   /api/v1/integrations/github/webhook     (HMAC-verified, no session)
GET    /api/v1/orgs/{org}/integrations/github/installations
POST   /api/v1/orgs/{org}/projects/{project}/source        (link repo or upload)
POST   /api/v1/orgs/{org}/projects/{project}/detections    → 202
GET    /api/v1/orgs/{org}/projects/{project}/builds[/{id}[/logs]]
POST   /api/v1/orgs/{org}/projects/{project}/environments/{env}/deployments  → 202
POST   /api/v1/orgs/{org}/.../deployments/{id}/rollback                       → 202
GET    /api/v1/orgs/{org}/.../releases
```

### Phase 4 — cloud connections, infrastructure, proposals
```
POST   /api/v1/orgs/{org}/cloud-connections            (returns role template + external ID)
POST   /api/v1/orgs/{org}/cloud-connections/{id}/verify
GET/POST /api/v1/orgs/{org}/.../environments/{env}/resources
POST   /api/v1/orgs/{org}/.../environments/{env}/plans  → 202
GET    /api/v1/orgs/{org}/proposals[/{id}]
POST   /api/v1/orgs/{org}/proposals/{id}/approve | /reject
```

### Phase 5–7
Domains, secrets, alerts, scans, budgets, AI conversations, webhooks. Specified in each phase's spec.
