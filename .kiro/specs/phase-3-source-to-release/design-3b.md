# Phase 3b: Builds design

## Module

`nimbora.modules.builds` sits above detection in the dependency order:
`builds → detection → sources → projects → orgs → identity → audit`.

| File | Role |
|---|---|
| `dockerfile.py` | Pure: confirmed spec → Dockerfile text (and the extra `.dockerignore` rules) |
| `context.py` | Safe extraction of a snapshot subtree into a private temp dir |
| `buildkit.py` | Runs `buildctl` (fixed argv, no shell), streams capped logs, honours timeout and cancellation, reads the image digest |
| `service.py`, `router.py` | API: start, list, get, logs, cancel |
| `workflows.py`, `activities.py` | `BuildImage` workflow |
| `nimbora.api.webhooks` | Composition: the GitHub webhook calls `sources.handle_webhook`, then starts builds for pushes |

## Table `builds` (migration 0003, RLS)

`org_id`, `project_id` (composite FK), `detection_id`, `snapshot_id`, `status`
(`queued`/`running`/`succeeded`/`failed`/`canceled`), `trigger` (`manual`/`push`), `ref`,
`commit_sha`, `spec jsonb` (copy of the confirmed spec), `image_ref`, `image_digest`,
`workflow_id`, `log_key`, `log_bytes`, `error`, `started_at`, `finished_at`, `created_by_user_id`.

## Generated Dockerfiles

All instructions are fixed text. Values from the spec appear only:

- as JSON strings inside exec-form arrays (`RUN ["sh","-c", <json string>]`, `CMD [...]`), so no
  value can start a new Dockerfile instruction; newlines and control characters are already
  rejected by the spec schema;
- in base image tags, after strict validation (`node` major `^\d{1,2}$`, Python/Go
  `^\d+\.\d+$`; otherwise the default version is used);
- as a port number (an integer).

| Runtime | Image | Runs as |
|---|---|---|
| node (server) | `node:<major|22>-bookworm-slim`, corepack for pnpm/yarn, `oven/bun:1-slim` for bun | `node` |
| node (static output) | build stage as above → `nginxinc/nginx-unprivileged:1.29-alpine` | nginx (uid 101), port 8080 |
| python | `python:<ver|3.13>-slim`; uv copied from `ghcr.io/astral-sh/uv`, poetry via pip | uid 10001 |
| go | `golang:<ver|1.25>-bookworm` build (CGO off) → `gcr.io/distroless/static-debian12:nonroot` | nonroot |
| static | `nginxinc/nginx-unprivileged:1.29-alpine` | nginx, port 8080 |
| docker | the repository's Dockerfile | as defined by the repository |

The generated Dockerfile lives in a separate directory (`--local dockerfile=`), so repository
files cannot replace it. A `Dockerfile.dockerignore` next to it combines the repository's
`.dockerignore` with `.git`, `.env`, `.env.*` (keeping `.env.example`).

## Running BuildKit

```
buildctl --addr <NIMBORA_BUILDKIT_ADDR> build --progress=plain
  --frontend dockerfile.v0 --local context=<ctx> --local dockerfile=<dfdir> [--opt filename=<name>]
  --output type=image,name=<registry>/<prefix>/<org_id>/<project_id>:<build_id>,push=true[,registry.insecure=true]
  --metadata-file <tmp>/metadata.json
```

`DOCKER_CONFIG` points to a temporary directory holding `config.json` (mode 0600) with
registry credentials. stderr/stdout stream into the build log up to the cap. When the cap is
reached, a single truncation notice is written and the rest is discarded. The activity heartbeats
while streaming; cancellation or timeout kills `buildctl` (BuildKit then cancels the solve).

## Workflow

```
BuildImage(build_id, org_id)
  prepare_build   snapshot for the build's commit, status → running        (10 min, 3 attempts)
  run_build       context + Dockerfile + buildctl, digest, status → succeeded
                  (timeout = build timeout + 5 min, heartbeat 60 s, 1 attempt)
  on failure      mark_build_failed(safe message)
  on cancel       mark_build_canceled
```

## Isolation (Compose)

- `buildkit`: `moby/buildkit:v0.35.2-rootless`, with seccomp/apparmor unconfined and
  `systempaths=unconfined` as BuildKit's rootless docs require. It has CPU and memory limits and
  sits on the `builder` network only.
- `registry`: `registry:3` with htpasswd (bcrypt) auth, on `builder`; published on
  `127.0.0.1:5000` so the local Docker host (3c) can pull.
- `worker`: joins `nimbora` and `builder`. The API, Postgres, and Valkey are not on `builder`.
- Residual risks (documented): build steps have internet access (needed for package installs);
  the build cache is shared across organizations; there is no mTLS between the worker and
  buildkitd on the private network.

## Verification plan

The development sandbox cannot run BuildKit (its seccomp policy blocks the user-namespace
mounts BuildKit needs). So:
- Locally, unit and integration tests drive the real workflow with a stand-in `buildctl` that
  behaves like the real CLI (progress on stderr, metadata file, exit codes, honours signals).
- CI starts rootless BuildKit and a registry. It builds fixture apps for every runtime through
  the real workflow, then pulls and runs the images and checks they respond and run as non-root.
