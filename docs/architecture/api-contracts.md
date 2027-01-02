# API contracts

Status: draft v0.1. The generated OpenAPI document (`GET /api/v1/openapi.json`) is the source of
truth for implemented endpoints. This document defines conventions and the planned surface.

## Conventions

- Base path: `/api/v1`. Breaking changes require `/api/v2`.
- Content type: `application/json`; errors use `application/problem+json` (RFC 9457).
- Authentication: `Authorization: Bearer <token>` only. Session tokens (`nbs_…`) come from
  sign-in; API tokens (`nbt_…`) are org-scoped. The API never reads cookies; the web app keeps
  the session token in its own HttpOnly cookie (ADR-0005), so the API has no CSRF surface.
  Invalid or missing tokens get `401` with `WWW-Authenticate: Bearer`.
- Tenancy in the path: `/api/v1/orgs/{org_slug}/...`. Org membership is checked before anything else.
  Non-members get `404`.
- Pagination: cursor-based. `?limit=` (default 50, max 200) and `?cursor=`. Response:
  `{ "items": [...], "next_cursor": "..." | null }`.
- Idempotency (Phase 3+): `POST` endpoints that start workflows accept `Idempotency-Key`;
  replays within 24 h return the original response.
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

## Phase 2 (implemented)

`{org}` is the organization slug. Non-members get `404`; members lacking the permission get `403`.
"Session only" endpoints reject API tokens with `403`.

| Method | Path | Permission | Notes |
|---|---|---|---|
| POST | `/auth/signup` | none | `{email, display_name, password, invitation_token?}` → `201 {token, expires_at, user}`. 10/h per IP. `403` (`signup-closed`) when sign-up is disabled (except first user / valid invitation). |
| POST | `/auth/login` | none | `{email, password}` → `200 {token, expires_at, user}`. 10/15 min per email, 50 per IP. Uniform `401`. |
| POST | `/auth/logout` | session only | `204`; revokes the current session. |
| GET/PATCH | `/me` | session only | `PATCH {display_name?, ui_mode?}` |
| POST | `/me/password` | session only | `{current_password, new_password}` → `204`; revokes other sessions. |
| GET | `/orgs` | any token | Orgs with your `role` and effective `permissions`. API tokens see only their org. |
| POST | `/orgs` | session only | `{slug, name}` → `201`; creator becomes owner. |
| GET / PATCH | `/orgs/{org}` | `org:read` / `org:write` | `PATCH {name}` |
| GET | `/orgs/{org}/members` | `member:read` | paginated |
| PATCH | `/orgs/{org}/members/{user_id}` | `member:write` (+`owner:manage` for owner changes) | `{role}`; `409` for last owner |
| DELETE | `/orgs/{org}/members/{user_id}` | `org:read` to leave, `member:write` to remove | revokes the member's API tokens |
| GET / POST | `/orgs/{org}/invitations` | `member:write` | `POST {email, role}` → `201 {token, invitation}` (token shown once) |
| DELETE | `/orgs/{org}/invitations/{id}` | `member:write` | pending only |
| POST | `/invitations/accept` | session only | `{token}`; email must match; `404` otherwise |
| GET / POST | `/orgs/{org}/tokens` | `token:write` | `POST {name, scopes[], expires_in_days≤365}` → `201 {token, api_token}`. Lists own tokens, or all with `token:admin`. |
| DELETE | `/orgs/{org}/tokens/{id}` | `token:write` | own tokens, or any with `token:admin` |
| GET / POST | `/orgs/{org}/projects` | `project:read` / `project:write` | `POST {slug, name, description?}` |
| GET / PATCH / DELETE | `/orgs/{org}/projects/{project}` | `project:read` / `project:write` / `project:delete` | |
| GET / POST | `/orgs/{org}/projects/{project}/environments` | `environment:read` / `environment:write` | `POST {name, kind, protected?}` |
| GET / PATCH / DELETE | `/orgs/{org}/projects/{project}/environments/{env}` | `environment:read` / `environment:write` / `project:delete` | `PATCH {kind?, protected?}` |
| GET | `/orgs/{org}/audit-events` | `audit:read` | newest first, paginated |

Paths are relative to `/api/v1`. Lists return `{items, next_cursor}`.
Role → permission mapping: `.kiro/specs/phase-2-identity-tenancy/design.md`.

## Phase 3a (implemented): integrations, sources, detection

| Method | Path | Permission | Notes |
|---|---|---|---|
| GET | `/orgs/{org}/integrations/github` | `integration:read` | `{enabled, app_slug, reason}` |
| POST | `/orgs/{org}/integrations/github/install` | `integration:write`, session only | `{install_url}` with a single-use state (10 min) |
| POST | `/integrations/github/callback` | session only | `{installation_id, code, state}`; `401` expired/used state, `403` state from another user or no GitHub access, `409` linked elsewhere |
| GET | `/orgs/{org}/integrations/github/installations` | `integration:read` | |
| DELETE | `/orgs/{org}/integrations/github/installations/{id}` | `integration:write` | unlinks in Nimbora only |
| GET | `/orgs/{org}/integrations/github/installations/{id}/repositories` | `integration:read` | live from GitHub |
| POST | `/integrations/github/webhook` | HMAC | `X-Hub-Signature-256`, `X-GitHub-Delivery`; body ≤ 25 MiB; `{status: processed\|duplicate\|ignored}` |
| GET / DELETE | `/orgs/{org}/projects/{project}/source` | `project:read` / `project:write` | |
| PUT | `/orgs/{org}/projects/{project}/source/github` | `project:write` | `{installation, repository_id, branch?, root_directory?}` |
| POST | `/orgs/{org}/projects/{project}/source/upload` | `project:write` | multipart `file` (.tar.gz/.zip ≤ 50 MiB), `root_directory?` → `201` |
| POST | `/orgs/{org}/projects/{project}/detections` | `project:write` | `202`; `409` no source; `503` workflows unavailable |
| GET | `/orgs/{org}/projects/{project}/detections[/{id}]` | `project:read` | newest first |
| PUT | `/orgs/{org}/projects/{project}/detections/{id}/confirmed-spec` | `project:write` | editable `AppSpec` fields; `409` unless succeeded |

## Phase 3b (implemented): builds

| Method | Path | Permission | Notes |
|---|---|---|---|
| GET | `/orgs/{org}/builds-status` | `project:read` | `{enabled, reason}` |
| POST | `/orgs/{org}/projects/{project}/builds` | `project:write` | `202`; `409` without a confirmed spec or source; `429` over the per-org limit; `503` not configured |
| GET | `/orgs/{org}/projects/{project}/builds[/{id}]` | `project:read` | newest first; `image_ref`, `image_digest`, `status`, `trigger`, `error` |
| GET | `/orgs/{org}/projects/{project}/builds/{id}/logs?offset=` | `project:read` | `{content, offset, next_offset, complete}`, 256 KiB pages |
| POST | `/orgs/{org}/projects/{project}/builds/{id}/cancel` | `project:write` | `202`; `409` unless queued or running |

The GitHub webhook response now includes `builds_started`.

## Phase 3c (implemented): releases and deployments

All paths are under `/orgs/{org}/projects/{project}/environments/{env}`.

| Method | Path | Permission | Notes |
|---|---|---|---|
| GET | `/status` | `environment:read` | `{environment_id, url, live_release, last_deployment, deployments_enabled, reason}` |
| GET | `/releases` | `environment:read` | newest first; `version`, `image_ref`, `image_digest`, `port`, `commit_sha` |
| GET | `/deployments[/{id}]` | `environment:read` | newest first; `kind` (`deploy`/`rollback`), `status`, `error`, requester, decider |
| POST | `/deployments` | `deployment:write` | body: exactly one of `build_id` (new release from a succeeded build) or `release_id` (roll back to an existing release). `202` with status `queued`, or `pending_approval` on protected environments. `404` unknown build/release; `409` another deployment pending or running; `503` no deploy agent configured |
| POST | `/deployments/{id}/approve` | `deployment:approve` | `409` unless `pending_approval`; `403` for the requester and for API tokens |
| POST | `/deployments/{id}/reject` | `deployment:approve` | same rules as approve |

`deployment:write` belongs to developers and up. `deployment:approve` belongs to admins and owners
and can never be granted to an API token. Deleting an environment or project tears down its
containers and routes (workflow `TeardownEnvironments`).

### Deploy agent (internal, Phase 3c)

Not part of the public API. Listens on port 8700 on a private network shared only with the
worker; every request needs `Authorization: Bearer $NIMBORA_DEPLOY_AGENT_TOKEN` (compared in
constant time).

| Method | Path | Purpose |
|---|---|---|
| GET | `/healthz` | liveness (no token) |
| POST | `/v1/deploy` | pull a digest-pinned image from the Nimbora registry, refuse root images, start it on the org network, wait for HTTP |
| PUT | `/v1/environments/{id}/route` | point the environment's hostname at a container |
| POST | `/v1/environments/{id}/prune` | remove the environment's containers except the one to keep |
| DELETE | `/v1/environments/{id}` | remove the route and every container of the environment |
| DELETE | `/v1/containers/{name}` | remove one Nimbora-managed container (failed deploys) |

### Phase 3d (implemented): sign in with GitHub

| Method | Path | Auth | Notes |
|---|---|---|---|
| GET | `/auth/providers` | none | `{github}`: true when the GitHub App and `NIMBORA_PUBLIC_WEB_URL` are set |
| POST | `/auth/github/start` | none | `{invitation_token?}` → `{authorize_url, state}`; state lives 10 minutes, single use. `503` if not configured |
| POST | `/auth/github/callback` | none | `{code, state}` → `{token, expires_at, user, created}`. Errors: `github-state-invalid` (400), `github-email-exists` (409), `github-no-verified-email` (400), `signup-closed` (403), `invalid-invitation` (400), `account-disabled` (403), `github-error` (502) |
| GET | `/me/identities` | session only | `{has_password, identities: [{provider, login, created_at, last_login_at}]}` |
| POST | `/me/identities/github/start` | session only | → `{authorize_url, state}` |
| POST | `/me/identities/github` | session only | `{code, state}` → identity; the state must belong to the same user. `409 identity-conflict` if either side is already linked |
| DELETE | `/me/identities/github` | session only | `204`; `409` for accounts without a password |

Start and callback endpoints share a limit of 30 requests per 15 minutes per IP.

## Phase 4a (implemented): AWS connections

All paths are under `/orgs/{org}/cloud`. The API never calls AWS; verification runs on the worker.

| Method | Path | Permission | Notes |
|---|---|---|---|
| GET | `/status` | `cloud:read` | `{aws_enabled, reason, principal_arn}` |
| GET | `/connections` | `cloud:read` | paginated |
| POST | `/connections` | `cloud:write` | `{name, default_region}` → `201`; Nimbora generates `external_id`. `409` duplicate name; `503` AWS not configured |
| GET | `/connections/{id}` | `cloud:read` | `status` is `pending`, `verifying`, `verified`, or `failed`; `last_error`, `account_id`, `verified_at` |
| PATCH | `/connections/{id}` | `cloud:write` | `{name?, default_region?, role_arn?}`; a new `role_arn` resets status to `pending` |
| DELETE | `/connections/{id}` | `cloud:write` | `204` |
| GET | `/connections/{id}/setup` | `cloud:read` | `{principal_arn, external_id, role_name, stack_name, template_version, trust_policy, template, commands}` |
| POST | `/connections/{id}/verify` | `cloud:write` | `202`; `409` without a role ARN or while verifying |

`cloud:read` belongs to every member; `cloud:write` to admins and owners. `cloud:write` cannot be
granted to API tokens.

## Phase 4b (implemented): infrastructure plans

All paths are under `/orgs/{org}/infra`. The API never runs OpenTofu; the worker does.

| Method | Path | Permission | Notes |
|---|---|---|---|
| GET | `/stacks?connection_id=` | `infra:read` | `[{id, name, connection_id, kind, region, status, spec, outputs, last_applied_at, open_plan_id}]` |
| GET | `/stacks/{id}` | `infra:read` | |
| GET | `/stacks/{id}/plans` | `infra:read` | paginated, newest first |
| POST | `/network-plans` | `infra:write` | `{connection_id, region, cidr_block}` (private, /16 to /20) → `202` plan. `409` if the connection is not verified with template `4b-1`+, or the stack has an open plan |
| POST | `/stacks/{id}/destroy-plans` | `infra:write` | `{confirm: "<stack name>"}` → `202`; `422` without the exact name |
| GET | `/plans/{id}` | `infra:read` | `status`: `planning`, `no_changes`, `awaiting_approval`, `applying`, `applied`, `failed`, `rejected`, `discarded`, `expired`; `summary {add, change, destroy, resources}`; `can_self_approve` |
| GET | `/plans/{id}/log` | `infra:read` | `{content, complete}` (OpenTofu output, capped, secrets redacted) |
| POST | `/plans/{id}/approve` | `infra:approve` | `{confirm?}`. `403` for the requester while another admin or owner exists; a sole admin must send `confirm` = stack name; `409` if expired or not awaiting approval |
| POST | `/plans/{id}/reject` | `infra:approve` | |
| POST | `/plans/{id}/discard` | `infra:write` | requester only |

Deleting a cloud connection answers `409` while any of its stacks holds resources.

## Phase 4c (implemented): apps on ECS

| Method | Path | Permission | Notes |
|---|---|---|---|
| POST | `/orgs/{org}/infra/network-plans` | `infra:write` | new field `load_balancer` (bool); `409` when turning it off while apps run |
| POST | `/orgs/{org}/infra/service-plans` | `infra:write` | `{connection_id, region, project, environment}` → `202` plan for the environment's service stack. `409` without a ready network with a load balancer, or with a role older than `4c-1` |
| GET | `/orgs/{org}/projects/{p}/environments/{e}/status` | `environment:read` | adds `target` (`local`/`aws`), `target_region`, `target_stack_id`; `url` is the load balancer address for AWS |

Deployments use the same endpoints as 3c. For AWS environments they do not need the deploy
agent. Stacks now have `kind` `network` or `service`, plus `environment_id` and `listener_port`.
Deleting an environment that runs on AWS answers `409` until its service stack is destroyed.

## Phase 4d (implemented): PostgreSQL

| Method | Path | Permission | Notes |
|---|---|---|---|
| POST | `/orgs/{org}/infra/postgres-plans` | `infra:write` | `{project, environment, instance_class?, storage_gb?, engine_version?}` → `202` plan. `409` unless the environment runs on AWS with a role at `4d-1`+; `409` when shrinking storage or lowering the version |

Stacks have `kind` `postgres`; outputs `host`, `port`, `database`, `username`, `secret_arn`
(never the password). Destroying a service stack answers `409` while its database exists.

## Phase 4e (implemented): static sites and drift

| Method | Path | Permission | Notes |
|---|---|---|---|
| POST | `/orgs/{org}/infra/site-plans` | `infra:write` | `{connection_id, project, environment, price_class?}` → `202`. `409` with a role older than `4e-1` or when the environment runs on ECS |
| POST | `/orgs/{org}/infra/stacks/{id}/drift-checks` | `infra:write` | `202`; result appears on the stack: `drift_status` (`unknown`/`in_sync`/`drifted`/`error`), `drift [{address, actions, attributes}]`, `drift_checked_at`, `drift_error` |
| POST | `/orgs/{org}/infra/stacks/{id}/replans` | `infra:write` | `202` plan with the stack's last applied settings (restores drift; needs approval) |

Environment status `target` can be `site` (URL `https://<id>.cloudfront.net/`).
```
GET/POST /api/v1/orgs/{org}/.../environments/{env}/resources
POST   /api/v1/orgs/{org}/.../environments/{env}/plans  → 202
GET    /api/v1/orgs/{org}/proposals[/{id}]
POST   /api/v1/orgs/{org}/proposals/{id}/approve | /reject
```

## Phase 5a (implemented): variables and secrets

| Method | Path | Permission | Notes |
|---|---|---|---|
| GET | `/orgs/{org}/projects/{p}/environments/{e}/variables` | `environment:read` | `{variables: [{name, secret, value, updated_at}], secrets_enabled, needed}`. `value` is `null` for secrets. `needed`: names the confirmed settings expect that are not set |
| PUT | `/orgs/{org}/projects/{p}/environments/{e}/variables/{name}` | `variables:write` | `{value, secret?}` creates or replaces. `422` bad or reserved name, value over 32 KiB or with NUL; `409` over 200 variables or 64 KiB, or a `PG*` name while a Nimbora database is attached; `503` for secrets without `NIMBORA_SECRETS_KEY` |
| DELETE | `/orgs/{org}/projects/{p}/environments/{e}/variables/{name}` | `variables:write` | `204`; `404` if unknown |

Names match `^[A-Z_][A-Z0-9_]{0,127}$`; `PORT` and the prefixes `NIMBORA_`, `AWS_`, `ECS_` are
reserved. Changes apply on the next deployment. The deploy agent's `POST /v1/deploy` takes an
`env` object (validated again) and never echoes request bodies in errors.

## Phase 5b (implemented): custom domains

| Method | Path | Permission | Notes |
|---|---|---|---|
| GET | `/orgs/{org}/projects/{p}/environments/{e}/domains` | `environment:read` | `{target, supported, reason, dns_target, domains: [{hostname, status, https_url}], records: [{purpose, hostname, type, name, value}], certificate: {status, hostnames, error}, plan_needed, max_domains}`. Status: `requesting`, `validating`, `ready`, `failed`, `live`, `removing` |
| POST | `…/domains` | `infra:write` | `{hostname}` → `201`; requests a certificate for all the environment's names. `422` invalid or reserved name; `409` not on AWS, role older than `5b-1`, duplicate in the organization, or more than 5 |
| DELETE | `…/domains/{hostname}` | `infra:write` | `200`; the name stays attached until a domain plan applies |
| POST | `…/domains/certificate-retries` | `infra:write` | after ACM failed (for example a CAA record) |
| POST | `…/domains/plans` | `infra:write` | `202 {kind, plan}`. `kind: network` adds the load balancer's HTTPS listener first; plan again after it applies. `409` while the certificate is not issued |

## Phase 5c (implemented): logs and metrics

| Method | Path | Permission | Notes |
|---|---|---|---|
| GET | `/orgs/{org}/projects/{p}/environments/{e}/logs?range=15m\|1h\|6h\|24h&limit=1..2000&search=` | `logs:read` | `{source: docker\|cloudwatch\|none, available, reason, lines: [{time, stream, message}], truncated}`. Newest lines, oldest first |
| GET | `/orgs/{org}/projects/{p}/environments/{e}/metrics?window=1h\|6h\|24h\|7d` | `environment:read` | `{source, available, reason, window, series: [{name, label, unit, points: [[time, value]]}], current}`. `current` (local only): one Docker sample |

Both answer `429` after 30 reads per user per minute and `503` when the workflow service is
down. The deploy agent gained `POST /v1/environments/{id}/logs` and `/stats` (own containers only).

## Phase 5d (implemented): alerts and notifications

| Method | Path | Permission | Notes |
|---|---|---|---|
| GET | `/orgs/{org}/notification-channels` | `org:read` | `{channels: [{id, name, kind, enabled, recipients, webhook_host, last_sent_at, last_error}], email_enabled, webhooks_enabled}`. URLs and secrets are never returned |
| POST | `/orgs/{org}/notification-channels` | `alerts:write` | `{kind: "email", name, recipients: [user_id]}` (members only) or `{kind: "webhook", name, url}` (https) → `201 {channel, signing_secret}` (webhooks: shown once). `503` without SMTP or `NIMBORA_SECRETS_KEY` |
| PATCH / DELETE | `/orgs/{org}/notification-channels/{id}` | `alerts:write` | `{name?, enabled?, recipients?, url?}`; deleting removes it from rules |
| POST | `/orgs/{org}/notification-channels/{id}/tests` | `alerts:write` | sends a sample; `{ok, error}` |
| GET | `/orgs/{org}/projects/{p}/environments/{e}/alerts` | `environment:read` | `{target, metrics, rules: [{…, state, description, last_value, last_checked_at, last_error}], events (last 50), checks_enabled}` |
| POST / PATCH / DELETE | `…/alerts[/{rule_id}]` | `alerts:write` | `{name, metric, threshold, duration_minutes (1–60), channel_ids, enabled}`. `409` when the target cannot measure the metric or over 20 rules |

Webhook body: `{"text": "...", "event": {id, state, rule, metric, threshold, value, organization,
project, environment, url, at}}`, headers `X-Nimbora-Timestamp` and `X-Nimbora-Signature:
sha256=HMAC(secret, timestamp + "." + body)`.

## Phase 5e (implemented): image scans

| Method | Path | Permission | Notes |
|---|---|---|---|
| GET | `/orgs/{org}/projects/{p}/scans` | `project:read` | `{enabled, scans: [{id, build_id, image_digest, trigger, status, critical, high, medium, low, unknown, error, created_at, finished_at}]}`: latest per build |
| GET | `/orgs/{org}/projects/{p}/builds/{id}/scan` | `project:read` | the latest scan with `findings` (at most 500, most severe first), `findings_total`, `scanner_version`, `db_updated_at`; `404` if never scanned |
| POST | `/orgs/{org}/projects/{p}/builds/{id}/scans` | `deployment:write` | `202`; `409` while one runs; `503` when scanning is off |

Environments gained `block_critical` (create and `PATCH`, `environment:write`). Deployments and
rollbacks to such an environment answer `409` (`urn:nimbora:problem:vulnerable-release`) unless
the release's latest scan succeeded without critical findings.

## Phase 5f (implemented): costs and budgets

| Method | Path | Permission | Notes |
|---|---|---|---|
| GET | `/orgs/{org}/costs` | `cloud:read` | `{month, connections: [{connection_id, name, costs_ready, status, refreshed_at, tag_status, error, currency, month_to_date, previous_month, environments: [{environment_id, project, environment, month_to_date, previous_month}], shared: [{name, …}], unattributed_month_to_date}]}` |
| GET | `/orgs/{org}/projects/{p}/environments/{e}/costs` | `environment:read` | `{available, reason, currency, month_to_date, previous_month, daily: [[day, amount]], estimated, refreshed_at}` |
| POST | `/orgs/{org}/cloud/connections/{id}/cost-refreshes` | `cloud:write` | `202 {"status": "started"}`; `409` with a role older than `5f-1`, while one runs, or within an hour of the last read |

Alert rules gained the metrics `cost` (month-to-date, environments on AWS) and
`vulnerabilities` (critical findings in the live release's latest scan, all targets).

## Phase 6a (implemented): AI explanations

| Method | Path | Permission | Notes |
|---|---|---|---|
| GET | `/orgs/{org}/assistant` | `org:read` | `{available, configured, enabled, provider, model, reason}` |
| PATCH | `/orgs/{org}` | `org:write` | `{ai_enabled}` turns explanations on or off (audited) |
| GET | `/orgs/{org}/projects/{p}/{builds\|deployments}/{id}/explanation` | `project:read` | the latest `{id, status, content, provider, model, input_chars, redactions, error, created_at, finished_at}`; `404` if none |
| POST | same | `deployment:write` | `202`; `409` if AI is off for the organization, the target did not fail, or one is running; `429` over the hourly limit; `503` if no provider is configured |

## Phase 6b (implemented): environment assistant

`{E}` is `/orgs/{org}/projects/{p}/environments/{env}/assistant`.

| Method | Path | Permission | Notes |
|---|---|---|---|
| GET | `{E}/conversations` | `logs:read` | `{conversations: [{id, title, created_by_user_id, created_at, updated_at}]}`, newest first, at most 50 |
| POST | `{E}/conversations` | `deployment:write` | `{question}` (1–2000 chars); `202` with the conversation; `409` if AI is off; `429` over `AI_ASSISTANT_TURNS_PER_HOUR`; `503` if no provider is configured |
| GET | `{E}/conversations/{id}` | `logs:read` | `{..., turns: [{id, question, status, answer, tool_calls: [{name, kind, arguments, ok, summary, proposal_id}], provider, model, input_chars, redactions, error, ...}], proposals: [...]}` |
| POST | `{E}/conversations/{id}/turns` | `deployment:write` | `{question}`; `202`; `409` while the last question is being answered |
| DELETE | `{E}/conversations/{id}` | `deployment:write` | `204`; removes its turns and proposals (audited) |
| GET | `{E}/proposals[?open=true]` | `logs:read` | `{proposals: [{id, kind, payload, reason, status (open, approved, rejected, expired), permission, result, error, expires_at, ...}]}` |
| POST | `{E}/proposals/{id}/approve` | signed-in session + the proposal's `permission` | runs the change as the approver; `result` holds `deployment_id` or `plan_id`; if the change fails its checks the error is returned and stored and the proposal stays open; `409` if decided or expired |
| POST | `{E}/proposals/{id}/reject` | same | nothing changes |

Proposal kinds: `set_variable` (`variables:write`), `delete_variable` (`variables:write`),
`rollback` (`deployment:write`), `database_size` (`infra:write`), and from 6c
`create_alert_rule` (`alerts:write`) and `app_size` (`infra:write`). Proposals carry
`auto_approved`.

## Published OpenAPI document (Phase 7a)

`docs/api/openapi.json` is generated from the code (`uv run python scripts/export_openapi.py`
in `apps/api`); a test fails when it is stale. The `nimbora` CLI (`apps/cli`) uses these
endpoints with an API token.

## Phase 6d (implemented): organizations' own AI endpoints

| Method | Path | Permission | Notes |
|---|---|---|---|
| GET | `/orgs/{org}/assistant/endpoint` | `org:read` | `{allowed, private_networks, configured, host, model, has_key, updated_at}` (never the URL path or key) |
| PUT | same | `org:write`, signed-in session | `{base_url, model, api_key?}`; omitted key keeps the stored one, `""` removes it; `403` if the instance does not allow organization endpoints; `422` for invalid URLs; `503` without `NIMBORA_SECRETS_KEY` |
| DELETE | same | `org:write` | `204`; back to the instance's provider |

`GET /orgs/{org}/assistant` gained `source` (`instance` or `organization`). New assistant read
tools: `list_builds`, `read_build_log` (`project:read`), `list_plans` (`infra:read`).

## Phase 6c (implemented): app sizes and auto-approval

| Method | Path | Permission | Notes |
|---|---|---|---|
| PATCH | `/orgs/{org}/projects/{p}/environments/{env}` | `environment:write`, plus `infra:write` for `app_size` / `app_tasks` | `app_size` (`small`, `medium`, `large`, `xlarge`), `app_tasks` (1–4): ECS only, from the next deployment |
| PATCH | `/orgs/{org}` | `org:write` | `{ai_auto_approve: [...]}` from `create_alert_rule`, `set_variable`, `delete_variable`, `rollback` (anything else is `422`); audited |

### Phase 6–7
 AI conversations, outgoing event webhooks. Specified in each phase's spec.
