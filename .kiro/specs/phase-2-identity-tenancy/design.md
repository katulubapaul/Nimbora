# Phase 2: Identity and tenancy design

## Module layout and dependencies

```
nimbora.modules.audit      audit_events: record(), list()
nimbora.modules.identity   users, sessions, api_tokens, passwords, principal resolution
nimbora.modules.orgs       organizations, memberships, invitations, roles/permissions, require()
nimbora.modules.projects   projects, environments
nimbora.api.onboarding     sign-up flow (identity + orgs invitations in one transaction)
```

import-linter layers inside modules: `projects → orgs → identity → audit`. `system` stays
independent. A module may import another module's `service`, `schemas`, `deps`, or
`permissions`, but not its `models`. Cross-module foreign keys use table-name strings.

## Request authentication

```
Authorization: Bearer nbs_…  → sessions (token_hash)   → Principal(kind="session", user_id, session_id)
Authorization: Bearer nbt_…  → api_tokens (token_hash) → Principal(kind="api_token", user_id, token_id,
                                                            token_org_id, scopes)
```

- `get_principal` dependency: parse the header, hash the token, and look it up. Reject if
  expired or revoked, or if the user is disabled. Session `last_seen_at` is refreshed at most
  every 5 minutes. Idle expiry = `last_seen_at + idle`, absolute = `created_at + absolute`.
- `require_session` rejects API tokens with `403` on account endpoints.

## Authorization

`require(permission)` is a dependency factory used by every org-scoped route:

1. Resolve `{org_slug}` and the membership of `principal.user_id`. For an API token, the org must
   equal `token_org_id`. Otherwise `404`.
2. Effective permissions = role permissions, intersected with scopes for API tokens.
3. If the permission is missing: write a `denied` audit event in its own transaction, then `403`.
4. Run `set_config('nimbora.org_id', org_id, true)` on the request's DB session so row-level
   security applies for the rest of the transaction.
5. Return `OrgContext(org, membership, principal, permissions)`.

### Roles → permissions

| Permission | viewer | developer | admin | owner |
|---|---|---|---|---|
| `org:read`, `member:read`, `project:read`, `environment:read` | ✓ | ✓ | ✓ | ✓ |
| `token:write` (own tokens) | ✓ | ✓ | ✓ | ✓ |
| `project:write`, `environment:write` | | ✓ | ✓ | ✓ |
| `org:write`, `member:write`, `project:delete`, `audit:read`, `token:admin` | | | ✓ | ✓ |
| `owner:manage` | | | | ✓ |

API token scopes may include any of the above except `token:write`, `token:admin`, and
`owner:manage`. Tokens cannot mint tokens or manage owners.

## Database

Migration `0001_identity_tenancy` creates the tables in `docs/architecture/data-model.md`
(Phase 2 section, updated): `users`, `sessions`, `organizations`, `memberships`,
`invitations`, `api_tokens`, `projects`, `environments`, `audit_events`.

- IDs are UUIDv7, generated in Python (`nimbora.core.ids.uuid7`). Being time-ordered, they also
  serve as pagination cursors.
- Emails and slugs are stored lowercase, enforced with `CHECK` constraints, so no `citext`
  extension is needed.
- RLS: `ENABLE` + `FORCE ROW LEVEL SECURITY` on `projects`, `environments`, `audit_events`:
  ```sql
  USING (org_id = nullif(current_setting('nimbora.org_id', true), '')::uuid)
  ```
  `audit_events` also allows inserting rows with `org_id IS NULL` (account-level events).
- Grants: if `NIMBORA_DATABASE_APP_ROLE` is set when migrations run, the migration grants that
  role DML on all tables except `audit_events` (`SELECT, INSERT` only).
- Compose: the `postgres` init script creates `nimbora_app` (`NOSUPERUSER NOBYPASSRLS`).
  Migrations run as the owner; the API connects as `nimbora_app`.

Tables without RLS (`users`, `sessions`, `api_tokens`, `organizations`, `memberships`,
`invitations`) are looked up before an organization context exists (login, token resolution,
invitation acceptance). Their isolation comes from service-layer filters, covered by tests.

## Transactions

One `AsyncSession` per request (`get_db`). Handlers that write call `await db.commit()`
explicitly. An exception means no commit, and the session is rolled back on close. Audit events
for successful changes are added to the same session before commit. Denial events use a
separate short session so they persist even though the request fails.

## Rate limiting

A fixed window in Redis (`INCR` + `EXPIRE` in one pipeline). Keys are
`rl:{name}:{sha256(identifier)}`, so emails are not stored in clear text in Redis. If Redis is
unreachable, the limiter raises `ServiceUnavailable` and the request gets `503`. Client IP comes
from the ASGI scope; uvicorn rewrites it from `X-Forwarded-For` only for `FORWARDED_ALLOW_IPS`.

## API surface

```
POST   /api/v1/auth/signup              {email, display_name, password, invitation_token?} → 201 SessionOut
POST   /api/v1/auth/login               {email, password}                                 → 200 SessionOut
POST   /api/v1/auth/logout                                                                → 204
GET    /api/v1/me                       → MeOut (user + memberships)
PATCH  /api/v1/me                       {display_name?, ui_mode?}
POST   /api/v1/me/password              {current_password, new_password}                  → 204
GET    /api/v1/orgs                     POST /api/v1/orgs {slug, name}
GET    /api/v1/orgs/{org}               PATCH {name}
GET    /api/v1/orgs/{org}/members       PATCH|DELETE /members/{user_id}
GET    /api/v1/orgs/{org}/invitations   POST {email, role} → 201 (token once)   DELETE /invitations/{id}
POST   /api/v1/invitations/accept       {token}
GET    /api/v1/orgs/{org}/tokens        POST {name, scopes, expires_in_days} → 201 (token once)  DELETE /tokens/{id}
GET    /api/v1/orgs/{org}/projects      POST {slug, name, description?}
GET    /api/v1/orgs/{org}/projects/{project}   PATCH {name?, description?}   DELETE
GET    /api/v1/orgs/{org}/projects/{project}/environments   POST {name, kind, protected?}
GET    /api/v1/orgs/{org}/projects/{project}/environments/{env}   PATCH {kind?, protected?}   DELETE
GET    /api/v1/orgs/{org}/audit-events  ?limit&cursor
```

Lists return `{items, next_cursor}`.

## Web (backend-for-frontend)

- `lib/session.ts`: read/write the session cookie (`__Host-nimbora_session` when secure,
  `nimbora_session` in development over http). Server-only.
- `lib/api/server.ts`: an `ApiClient` with the bearer token from the cookie. It forwards the
  client's `user-agent` and `x-forwarded-for`.
- Server actions (`app/**/actions.ts`) validate input with zod, call the API, and map problem
  details to form errors. Next.js server actions reject cross-origin POSTs (Origin check), and
  the cookie is `SameSite=Lax`. Together these provide CSRF protection for the web tier.
- `(app)` route group: requires a session and redirects to `/login` otherwise. A `401` from the
  API clears the cookie.
- The UI mode comes from `/me`. Navigation items that are Advanced-only are hidden in Simple
  Mode.

## Threats addressed

T-01 (Argon2id, rate limits, uniform login failure), T-03 (BFF + server-action Origin checks +
SameSite), T-04 (404 for non-members, org-scoped queries, RLS), T-05 (role rules, last-owner
invariant), T-11 (append-only audit via grants), T-12 (auth rate limits).
