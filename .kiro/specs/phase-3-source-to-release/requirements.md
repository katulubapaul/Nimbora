# Phase 3: Source to release requirements

Phase 3 takes a project from source code to a running release. It ships in three increments, each
reviewed and merged separately:

| Increment | Scope | Status |
|---|---|---|
| **3a** | GitHub App connection, archive uploads, source snapshots, deterministic app detection, Temporal worker | This document, implemented |
| 3b | Isolated BuildKit builds from snapshots, image registry, build logs, auto-build on push | Implemented (`requirements-3b.md`, `design-3b.md`, `tasks-3b.md`) |
| 3c | Releases, deployment and rollback workflows to a local Docker target; protected-environment approvals | Implemented (`spec-3c.md`) |
| 3d | GitHub sign-in | Implemented (`spec-3d.md`) |

### Decisions taken for this phase (change via spec update)

| Question | Decision |
|---|---|
| First deployment target (3c) | A local Docker host, so source-to-running works before AWS (Phase 4). |
| GitHub test environment | No test GitHub App was provided. GitHub API calls are tested against a simulated GitHub that checks request shapes and JWT signatures. **They are not verified against real GitHub** until someone runs the manual checklist in `docs/integrations/github-app.md`. |
| GitHub sign-in | Moves to 3b, which reuses the GitHub App's OAuth credentials. |
| Where snapshots are stored | A filesystem artifact store (a volume shared by the API and the worker). Object storage (S3) arrives with Phase 4. |
| AI in detection | None. Detection is deterministic; AI explanations come in Phase 6. |

## 3a requirements

### R1: Connecting GitHub

1. WHEN an admin chooses "Connect GitHub", THE SYSTEM SHALL create a single-use state value bound
   to the user and organization (valid 10 minutes) and send the user to the GitHub App install page.
2. WHEN GitHub redirects back with an installation ID, OAuth code, and state, THE SYSTEM SHALL
   accept the installation only if the state matches the same signed-in user, and GitHub
   confirms (through the user's OAuth token) that this user can access that installation.
   The user OAuth token SHALL be discarded after the check.
3. An installation SHALL be linked to at most one Nimbora organization.
4. THE SYSTEM SHALL NOT store GitHub installation tokens. It SHALL mint them on demand from the
   App private key and use them only for the operation in progress.
5. Members with `integration:read` SHALL list linked installations and the repositories each
   one exposes. Members with `integration:write` SHALL link and unlink installations.
6. WHEN the GitHub App is not configured on the instance, THE SYSTEM SHALL say so and SHALL NOT
   offer GitHub features as working.

### R2: Webhooks

1. THE SYSTEM SHALL verify `X-Hub-Signature-256` with HMAC-SHA256 and a constant-time comparison,
   and reject unsigned or wrongly signed deliveries with `401`.
2. THE SYSTEM SHALL record each `X-GitHub-Delivery` ID and ignore repeated deliveries.
3. `installation` events (`deleted`, `suspend`, `unsuspend`) SHALL update the installation status.
4. `push` events to a linked repository's tracked branch SHALL record the pushed commit on the
   project source. (Automatic builds come in 3b.)
5. Webhook bodies SHALL be accepted up to 25 MiB (GitHub's maximum). Other routes keep the
   default limit.

### R3: Project sources

1. A project SHALL have at most one source: a GitHub repository (with branch and optional root
   directory) or an uploaded archive.
2. Linking a repository SHALL require `project:write`, and the repository must be accessible to
   one of the organization's active installations.
3. Uploads SHALL accept `.tar.gz`/`.tgz` and `.zip` archives up to 50 MiB, and SHALL be stored
   as a snapshot with size and SHA-256.

### R4: Detection

1. WHEN a member with `project:write` requests detection, THE SYSTEM SHALL create a detection
   record, answer `202`, and run a Temporal workflow that obtains a snapshot (downloading the
   commit tarball for GitHub sources) and analyzes it.
2. Analysis SHALL NOT execute or extract repository content. It SHALL read only an allowlist of
   manifest files, each up to 256 KiB, and SHALL enforce limits on archive size, entry count, and
   total uncompressed size. Symlinks, devices, absolute paths, and `..` paths SHALL be ignored.
3. Detection SHALL recognize at least: Dockerfile; Node.js (Next.js, Vite/static SPA, Express,
   Fastify, NestJS) with npm/pnpm/yarn/bun; Python (Django, FastAPI, Flask) with pip/uv/Poetry;
   Go; plain static sites. It SHALL infer build and start commands, port, runtime version, required
   services (PostgreSQL, Redis, MySQL, MongoDB), and environment variable names (never values).
4. Each result SHALL list the evidence (file and reason) behind its conclusions and a confidence.
5. Members with `project:write` SHALL edit and confirm the detected spec. The confirmed spec is
   what 3b builds.
6. Failures SHALL be shown with a safe message (no stack traces, tokens, or internal paths).

### R5: Operations

1. A worker process (`python -m nimbora.worker`) SHALL run the workflows and activities.
2. Compose SHALL run Temporal (development server with persistent storage), the worker, and a
   shared artifact volume.
3. `/readyz` SHALL include Temporal when it is configured.

### R6: Web

1. An organization Integrations page shows GitHub status, linked installations, and "Connect GitHub".
2. The project page shows the source (link a repository, upload an archive, change, or remove it),
   starts detection, shows progress, and lets members edit and confirm the result.
3. Uploads go through a web route handler that checks the request's Origin and streams the file
   to the API.
