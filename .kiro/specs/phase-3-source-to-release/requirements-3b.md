# Phase 3b: Builds requirements

### Decisions taken for this increment (change via spec update)

| Question | Decision |
|---|---|
| Image registry | Compose ships CNCF Distribution (`registry:3`) with htpasswd authentication, reachable only from the builder network and `127.0.0.1`. Any registry can be configured instead (`NIMBORA_REGISTRY`, credentials). |
| Build isolation | Rootless BuildKit in its own container (`moby/buildkit:*-rootless`) on a separate network that cannot reach Postgres, Valkey, the API, or the worker. MicroVM isolation (Firecracker/Kata) is a later hardening option. |
| GitHub sign-in | Moved to Phase 3c. Builds and their isolation filled this increment. |
| Build cache | Shared by all organizations on one BuildKit instance. Cache keys are content-addressed. Per-organization builders are a Phase 7 hardening item (residual risk documented). |

## Requirements

### R1: Triggering builds

1. WHEN a member with `project:write` starts a build, THE SYSTEM SHALL require a confirmed app
   spec, record a build, answer `202`, and run it as a Temporal workflow.
2. The build SHALL use a fresh snapshot: the tracked branch head for GitHub sources, the latest
   upload for archive sources.
3. WHEN a push to the tracked branch arrives for a project with a confirmed spec, THE SYSTEM SHALL
   start a build for the pushed commit automatically.
4. Each organization SHALL have at most 2 queued or running builds (configurable). Over the limit,
   the API answers `429`.
5. Members with `project:write` SHALL be able to cancel a queued or running build.

### R2: Running builds

1. For runtimes other than `docker`, THE SYSTEM SHALL generate a Dockerfile from the confirmed spec.
   Generated images SHALL run as a non-root user. Commands SHALL be embedded in JSON exec form,
   so no value can inject Dockerfile instructions.
2. For `docker`, THE SYSTEM SHALL use the repository's Dockerfile as-is.
3. The build context SHALL be extracted from the snapshot into a private temporary directory,
   with regular files only and limits on total size. Nothing from the context is executed on the
   worker. When the repository has no `.dockerignore`, THE SYSTEM SHALL add one that excludes
   `.git` and `.env*` so local secrets are not baked into images.
4. THE SYSTEM SHALL build with BuildKit (`buildctl`), push to the configured registry, and record
   the image reference and digest.
5. Builds SHALL time out (default 30 minutes). Logs SHALL be capped (default 5 MiB) and stored in
   the artifact store.

### R3: Viewing builds

1. Members with `project:read` SHALL list builds (newest first) and see status, trigger, commit,
   image reference and digest, duration, and safe error messages.
2. Build logs SHALL be readable while the build runs (offset-based) and afterwards.

### R4: Operations and security

1. WHEN `NIMBORA_BUILDKIT_ADDR` is not set, build endpoints SHALL answer `503` with a clear
   message, and the UI SHALL say that builds are not configured.
2. Compose SHALL run BuildKit rootless and the registry on a `builder` network. Only the worker
   joins both networks. The registry SHALL require authentication for pulls and pushes.
3. Registry credentials SHALL be passed to `buildctl` through a private Docker config file
   created by the worker (mode 0600), never on the command line or in logs.
