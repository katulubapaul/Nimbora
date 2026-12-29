# Phase 3a: tasks

- [x] 1. Core: artifact store, Temporal client, per-path body limits, settings
- [x] 2. Migration 0002 (installations, deliveries, sources, snapshots, detections) with RLS and grants
- [x] 3. Sources module
  - [x] 3.1 Safe archive reader (+ tests with hostile archives)
  - [x] 3.2 GitHub client: App JWT, installation tokens, OAuth code exchange, repos, tarball
  - [x] 3.3 Install flow and installations API — _R1_
  - [x] 3.4 Webhook endpoint — _R2_
  - [x] 3.5 Project sources and uploads — _R3_
- [x] 4. Detection module
  - [x] 4.1 AppSpec and detectors (+ fixture-based tests) — _R4.3, R4.4_
  - [x] 4.2 Detection service and API — _R4.1, R4.5, R4.6_
  - [x] 4.3 Temporal workflow, activities, worker — _R4.1, R5.1_
- [x] 5. Tests against real Postgres, Redis, Temporal dev server, and a simulated GitHub
- [x] 6. Web: integrations page, callback, project source/upload, detections — _R6_
- [x] 7. Compose (Temporal, worker, artifact volume), CI, docs (GitHub App setup guide)

## Verification notes

- Backend: 162 tests pass (93% coverage). Integration tests run against real PostgreSQL 16, Redis 6.2, a Temporal
  dev server (CLI 1.11 / server 1.33) with the production worker code in-process, and a simulated
  GitHub over HTTP that verifies RS256 App JWTs, OAuth client credentials, and installation tokens.
  Covered: hijack attempts (foreign installation, another user's state, reused state), one org per
  installation, webhook signature/replay/suspension, push tracking by branch, uploads (tar.gz, zip,
  size and format limits, path traversal in filenames and root directories), detection success
  and failure paths, confirmation validation, Temporal unavailable (`503`, no row created),
  tenant isolation, and role checks.
- Hostile archives (symlinks, `..`, absolute paths, FIFOs, entry and size bombs, truncation) are
  covered by unit tests, along with 20 detector fixtures.
- Web: 36 vitest tests; ESLint, `tsc`, and `next build` pass.
- Browser walkthrough (9 checks, real services + worker + simulated GitHub): upload → analyze →
  confirm with edits, control-character rejection, a 12 MiB upload passing through the web route
  intact, the GitHub install round trip, choosing a repository, and Next.js detection from a GitHub
  tarball. No CSP violations.
- **Not verified:** real github.com (no test App available; checklist in
  `docs/integrations/github-app.md`), and the Compose stack locally (no Docker here; the CI
  `images` job runs it, including an upload and detection through the worker).
