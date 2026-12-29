# Phase 2: Identity and tenancy requirements

## Introduction

Phase 2 adds user accounts, organizations with roles, projects and environments, scoped API
tokens, and an append-only audit log. Every later phase depends on its authorization model.

### Decisions taken for this phase (change via spec update)

| Question | Decision | Reason |
|---|---|---|
| Sign-in methods | Email + password only. GitHub sign-in moves to Phase 3 with the GitHub App. | The GitHub App also provides user OAuth; building it twice would be wasted work. |
| Instance admin role | Not in Phase 2. | Org owners cover current needs; an instance role adds a privilege tier to secure. |
| Sign-up policy | `NIMBORA_SIGNUP_ENABLED` (default `true`). When `false`, only the first user or someone holding a valid invitation can sign up. | Lets a self-hoster bootstrap and then close the instance. |
| How the browser authenticates | The web app is a backend-for-frontend. It keeps the session token in an HttpOnly cookie on its own origin and calls the API with `Authorization: Bearer`. The API accepts bearer tokens only. | No cookies at the API means no CSRF surface there, and the API stays private to the web tier (ADR-0005). |

Out of scope: OIDC/GitHub sign-in, MFA, email delivery (invitation links are shown to the
inviter to share), org deletion, instance admin.

## Requirements

### R1: Accounts

1. WHEN a visitor signs up with email, display name, and password, THE SYSTEM SHALL create the
   user, start a session, and return a session token once.
2. Passwords SHALL be 12–128 characters, SHALL NOT equal the email, and SHALL be stored as
   Argon2id hashes.
3. Emails SHALL be normalized to lowercase and be unique.
4. WHEN `NIMBORA_SIGNUP_ENABLED=false`, THE SYSTEM SHALL reject sign-up with `403` unless no user
   exists yet or the request carries a valid, unexpired invitation token for that email.
5. WHEN login credentials are wrong or the account is disabled, THE SYSTEM SHALL return the same
   `401` response and take similar time, whether or not the email exists.
6. Users SHALL be able to update their display name and UI mode (`simple` | `advanced`).
7. WHEN a user changes their password, THE SYSTEM SHALL require the current password and revoke
   all of that user's other sessions.

### R2: Sessions and tokens

1. Session tokens and API tokens SHALL be 256-bit random values with a type prefix
   (`nbs_`, `nbt_`), stored only as SHA-256 hashes.
2. Sessions SHALL expire after 7 days idle or 30 days total (configurable) and SHALL be revocable
   by logout.
3. API tokens SHALL belong to one organization and one creating user, SHALL have an expiry
   (≤ 365 days), and SHALL carry scopes that are a subset of known permissions.
4. An API token's effective permissions SHALL be the intersection of its scopes and the creating
   user's current role in the token's organization. Removing the user from the organization
   SHALL make the token useless immediately.
5. API tokens SHALL NOT be able to use account endpoints (`/me`, password change, logout,
   creating organizations, accepting invitations) or create other API tokens.
6. WHEN a request has a missing, malformed, expired, or revoked token, THE SYSTEM SHALL return
   `401` with `WWW-Authenticate: Bearer`.

### R3: Organizations, roles, memberships

1. An authenticated user SHALL be able to create an organization with a unique slug and become
   its `owner`.
2. Roles are `owner`, `admin`, `developer`, `viewer`, mapped to permissions in code (see design).
3. WHEN a principal requests any resource under an organization it is not a member of, THE
   SYSTEM SHALL respond `404`, never `403`.
4. WHEN a member lacks the required permission, THE SYSTEM SHALL respond `403` and record an
   audit event with outcome `denied`.
5. Only owners SHALL grant the owner role, change an owner's role, or remove an owner. Admins
   SHALL manage `admin`, `developer`, and `viewer` members.
6. An organization SHALL always keep at least one owner; operations that would remove the last
   owner SHALL fail with `409`.
7. Members SHALL be able to leave an organization, subject to R3.6.

### R4: Invitations

1. Users with `member:write` SHALL be able to invite an email address with a role no higher than
   their own. The invitation token is returned once, expires in 7 days, and is stored hashed.
2. An authenticated user whose email matches the invitation SHALL be able to accept it once and
   become a member with the invited role.
3. Invitations SHALL be listable and revocable by users with `member:write`.

### R5: Projects and environments

1. Members with `project:write` SHALL create and update projects (slug unique per organization).
2. Members with `environment:write` SHALL create and update environments within a project
   (name unique per project, kind `production` | `staging` | `preview` | `development`,
   `protected` flag).
3. Deleting a project or environment SHALL require `project:delete`.
4. All roles SHALL be able to read projects and environments of their organization.

### R6: Tenant isolation

1. Every tenant-owned table SHALL have `org_id`, and every query SHALL filter by it.
2. Tables `projects`, `environments`, and `audit_events` SHALL enforce Postgres row-level
   security keyed on a transaction-local setting. Without the setting, they SHALL return no rows.
3. The API SHALL connect with a non-superuser role without `BYPASSRLS`. The role SHALL have
   only `SELECT, INSERT` on `audit_events`.

### R7: Audit log

1. Every state-changing operation and every `403` on an organization resource SHALL write an
   audit event (actor, organization, action, target, outcome, request ID, IP, user agent).
   Successful changes SHALL be written in the same transaction as the change.
2. Failed logins SHALL be recorded without the attempted password.
3. Members with `audit:read` SHALL list their organization's events, newest first, with cursor
   pagination.

### R8: Abuse protection

1. Login SHALL be limited to 10 attempts per email and 50 per client IP per 15 minutes.
   Sign-up SHALL be limited to 10 per IP per hour. Over the limit, the API returns `429` with
   `Retry-After`.
2. WHEN Redis is unavailable, auth endpoints SHALL fail closed with `503`.

### R9: Web

1. Sign-up, sign-in, and sign-out pages. The session cookie is `HttpOnly`, `SameSite=Lax`, and
   `Secure` (with the `__Host-` prefix) outside development.
2. Organization list and creation; project list/creation; project page with environments.
3. Members page: list, invite (shows the link once), change role, remove.
4. Settings page: display name, Simple/Advanced mode, password change.
5. Advanced Mode additionally shows API tokens, the audit log, and resource IDs. Simple Mode
   hides them from navigation; access is still governed by permissions on the API.
6. All mutations use server actions with zod validation; API errors appear as form errors.
