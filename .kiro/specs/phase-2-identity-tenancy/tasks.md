# Phase 2: Identity and tenancy tasks

- [x] 1. Core building blocks
  - [x] 1.1 UUIDv7, token generation/hashing, domain error classes, pagination helpers
  - [x] 1.2 Request DB session dependency, tenant setting helper, request metadata
  - [x] 1.3 Redis fixed-window rate limiter (fail closed) — _R8_
- [x] 2. Database
  - [x] 2.1 ORM models for audit, identity, orgs, projects
  - [x] 2.2 Migration 0001 with constraints, indexes, RLS policies, app-role grants — _R6_
- [x] 3. Audit module — _R7_
- [x] 4. Identity module
  - [x] 4.1 Password policy and Argon2id hashing off the event loop — _R1.2_
  - [x] 4.2 Login, logout, sessions, principal resolution — _R1.5, R2_
  - [x] 4.3 `/me`, profile update, password change — _R1.6, R1.7_
- [x] 5. Orgs module
  - [x] 5.1 Roles/permissions and `require()` — _R3.2–R3.4_
  - [x] 5.2 Organizations, members, last-owner invariant — _R3_
  - [x] 5.3 Invitations — _R4_
  - [x] 5.4 API tokens (management) — _R2.3–R2.5_
  - [x] 5.5 Audit log endpoint — _R7.3_
- [x] 6. Sign-up flow with sign-up policy and invitations — _R1.1, R1.4_
- [x] 7. Projects module — _R5_
- [x] 8. Backend tests against real Postgres/Redis: auth, isolation (API + RLS), roles,
      invitations, tokens, audit, rate limits
- [x] 9. Web — _R9_
  - [x] 9.1 Session cookie, authenticated API client, auth pages
  - [x] 9.2 App shell with org navigation and Simple/Advanced mode
  - [x] 9.3 Orgs, projects, environments, members, settings, tokens, audit pages
  - [x] 9.4 Tests (vitest) and browser walkthrough
- [x] 10. Compose app role, CI updates, docs (ADR-0005, API contracts, data model, security)

## Verification notes

- Backend: 114 tests (unit + integration) pass against real PostgreSQL 16 and Redis 6.2, 96%
  line coverage. The integration suite migrates a throwaway database as owner and runs the API
  as a `NOSUPERUSER NOBYPASSRLS` role. RLS, append-only audit grants, and cross-org foreign keys
  are tested directly at the SQL level. `alembic check` confirms the migration matches the models.
- Web: 26 vitest tests; ESLint, `tsc`, and `next build` pass.
- Browser walkthrough (Playwright, headless Chromium, production build, real API and database),
  23 checks: sign-up with validation, cookie flags, org/project/environment creation, conflict
  errors, invitation link → invitee sign-up, role-based UI, Simple vs Advanced navigation,
  API token creation and scoped use, 404 for forbidden pages, audit log contents, role change,
  sign-out, and no CSP violations in the console.
- Found and fixed during the walkthrough: forms lost their input after a failed submission
  (React resets uncontrolled forms), and pages the user lacked permission for showed a 500
  instead of the not-found page.
- Docker was not available locally; CI builds the images and smoke-tests the Compose stack,
  including sign-up and an org-scoped write as the least-privilege database role.
