# Phase 3a: Sources and detection design

## Modules

```
nimbora.core.artifacts     ArtifactStore protocol + LocalArtifactStore (validated keys, size caps)
nimbora.core.temporal      Temporal client factory, task queue name
nimbora.modules.sources    GitHub client, installations, webhooks, project sources, snapshots,
                           safe archive reader
nimbora.modules.detection  AppSpec, detectors (pure functions), detections, workflow, activities
nimbora.worker             Temporal worker entry point
```

Dependency order (import-linter): `detection → sources → projects → orgs → identity → audit`.
`nimbora.main` and `nimbora.worker` are independent top layers.

New permissions: `integration:read` (all roles) and `integration:write` (admin, owner). Both are
token-scopable.

## Data model (migration 0002)

| Table | RLS | Notes |
|---|---|---|
| `github_installations` | no (looked up by webhook before tenant is known) | `org_id`, `installation_id bigint unique`, `account_login`, `account_type`, `status` (`active`/`suspended`/`deleted`), `linked_by_user_id` |
| `webhook_deliveries` | no (instance-level) | `provider`, `delivery_id unique`, `event`, `action`, `installation_id`, `status`, `received_at`, `processed_at` |
| `project_sources` | yes | one per project (`project_id` unique, composite FK to `projects(id, org_id)`); `kind` (`github`/`upload`); GitHub fields: `installation_ref` (FK `github_installations.id`), `repository_id`, `repository_full_name`, `branch`; `root_directory`; `last_push_sha`, `last_push_at` |
| `source_snapshots` | yes | `project_id`, `kind`, `ref`, `commit_sha`, `artifact_key`, `size_bytes`, `sha256`, `created_by_user_id` |
| `app_detections` | yes | `project_id`, `snapshot_id`, `status` (`pending`/`running`/`succeeded`/`failed`), `requested_ref`, `workflow_id`, `detector_version`, `result jsonb`, `error`, `confirmed_spec jsonb`, `confirmed_by_user_id`, `confirmed_at`, `created_by_user_id` |

## GitHub App

Instance settings: `NIMBORA_GITHUB_APP_ID`, `…_APP_SLUG`, `…_CLIENT_ID`, `…_CLIENT_SECRET`,
`…_PRIVATE_KEY` (PEM), `…_WEBHOOK_SECRET`, `…_API_URL` (default `https://api.github.com`),
`…_WEB_URL` (default `https://github.com`). GitHub features are enabled only when all of
them are set.

Required App permissions: Contents read, Metadata read. Events: push. "Request user
authorization (OAuth) during installation" must be on, and the Setup URL must point to
`<web>/integrations/github/callback`.

### Install flow

```
Admin → POST /orgs/{org}/integrations/github/install        (integration:write)
      ← {install_url}  state = random 32 bytes; Redis gh-state:{sha256(state)} = {org_id, user_id}, TTL 600 s
Browser → GitHub install → redirect to web /integrations/github/callback?installation_id&code&state
Web route handler → POST /integrations/github/callback {installation_id, code, state}   (session)
API: GETDEL state (single use) → user must match
     → exchange code for user token (POST {web}/login/oauth/access_token)
     → GET /user/installations (user token), paginated → installation_id must be listed
     → GET /app/installations/{id} (App JWT) → account login/type
     → upsert github_installations (409 if linked to another org); audit integration.github.link
```

The App JWT is RS256 with `iat = now - 60`, `exp = now + 540`, and `iss = app_id`.
Installation tokens come from `POST /app/installations/{id}/access_tokens` and are never
persisted.

### Webhooks

`POST /api/v1/integrations/github/webhook` (no auth; HMAC). The body-size middleware allows
25 MiB for this path only. Processing order: verify signature → insert delivery (unique;
duplicate → `200 {"duplicate": true}`) → handle the event → mark it processed. Handlers set the
RLS tenant from the installation's org before touching tenant tables.

## Archive reading (`sources.archive`)

`open_archive(path)` returns a `SourceTree` with `paths` (regular files only) and
`read(path, max_bytes)`. Nothing is written to disk.

- tar(.gz) via `tarfile` iteration and zip via `zipfile`. Each entry is rejected if it is not a
  regular file or its path is absolute or contains `..`.
- A single shared top-level directory is stripped (GitHub tarballs use `owner-repo-sha/`).
- Limits: 20 000 entries, 2 GiB total declared uncompressed size, 256 KiB per manifest read.
  Exceeding a limit raises `ArchiveError` with a user-safe message.
- `root_directory` narrows the tree to a subdirectory (monorepos).

## Detection

Detectors are pure functions of a `SourceTree` that return partial `AppSpec`s with evidence.
The detection service merges them by priority: Dockerfile > framework-specific > language
default > static.

`AppSpec` fields: `runtime`, `framework`, `runtime_version`, `package_manager`,
`install_command`, `build_command`, `start_command`, `output_directory`, `port`, `dockerfile`,
`services[]`, `env_vars[]`, `root_directory`, `confidence`, `evidence[]`, `warnings[]`.

Commands come from untrusted repository content. They are only displayed and stored here; 3b runs
them inside isolated build containers, never on Nimbora hosts.

### Workflow

```
DetectApplication(detection_id, org_id)
  1. mark_running
  2. if no snapshot: fetch_github_snapshot (resolve branch → commit SHA, stream tarball ≤ 100 MiB to store)
  3. analyze_snapshot (open archive, run detectors, store result)
  on failure: mark_failed(safe message)
```

Activities are idempotent: they check the detection status first. Retries: fetch up to 3 times
with backoff. Analysis is retried once. Known failures raise non-retryable `ApplicationError` with
a safe message.

The API commits the detection row, then starts the workflow with ID `detect-{detection_id}`. If
Temporal is unreachable, it marks the row failed and answers `503`.

## Web

- `/orgs/[org]/integrations`: GitHub status, installations, Connect, Unlink.
- `/integrations/github/callback`: route handler that completes the install and redirects.
- Project page: a Source card (choose installation → repository → branch, or upload), an
  "Analyze" button, the detection list with a small client component that refreshes while work is
  in progress, and the detection detail with an editable spec form and Confirm.
- Upload: a `multipart/form-data` POST to the route handler `/orgs/[org]/projects/[project]/source/upload`.
  It requires an Origin equal to the request's own origin and a session, streams to the API
  (≤ 50 MiB), and answers `303` back to the project page.

## Threats addressed

T-02 (webhook HMAC + replay protection), T-07 partially (no execution or extraction during
detection, strict archive limits; build isolation in 3b), T-18 (GitHub URLs are instance
config, never user input), and a new T-22: installation hijacking (forged installation_id in the
callback), mitigated by the user-bound single-use state and the GitHub-side access check.
