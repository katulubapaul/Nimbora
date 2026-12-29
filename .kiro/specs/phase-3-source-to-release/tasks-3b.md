# Phase 3b: tasks

- [x] 1. Settings: BuildKit address, registry and credentials, limits, work dir
- [x] 2. Dockerfile generation per runtime (non-root, exec form, validated tags) + `.dockerignore` rules — _R2.1–R2.3_
- [x] 3. Safe context extraction (`SourceTree.copy_to`) with size limit and executable bits — _R2.3_
- [x] 4. `buildctl` runner: fixed argv, private DOCKER_CONFIG, capped and redacted logs, timeout, cancellation — _R2.4, R2.5, R4.3_
- [x] 5. `builds` table (migration 0003, RLS), service, API (start, list, get, logs, cancel), per-org limit — _R1, R3_
- [x] 6. `BuildImage` workflow and activities; worker registration — _R1.1, R1.5_
- [x] 7. Push-triggered builds via the API-layer webhook — _R1.3_
- [x] 8. Compose: rootless BuildKit, authenticated registry, isolated `builder` network — _R4.2_
- [x] 9. Web: Builds section, build page with live log and cancel
- [x] 10. Tests: unit (generator, runner), integration (workflow with stand-in buildctl), browser walkthrough, CI real builds

## Verification notes

- **Real BuildKit (CI `builds-e2e`):** six fixture apps (Express, Node static build, FastAPI,
  Go, static site, repository Dockerfile) go through Nimbora's own detection, Dockerfile
  generation, context preparation, and `buildctl` runner against `moby/buildkit:v0.35.2-rootless`.
  Images are pushed to an htpasswd-protected `registry:3.1.5`, then pulled by digest and run.
  Each answers HTTP, none runs as root, and the FastAPI image does not contain the repository's
  `.env`.
- **Compose (CI `images`):** upload → detection → confirm → build in the stack's own rootless
  BuildKit → pull from the bundled registry with credentials → run → HTTP check. Also checked:
  the API container cannot reach BuildKit.
- **Local:** 196 backend tests (93% coverage). The workflow runs against real Postgres, Redis,
  and Temporal with a stand-in `buildctl` that records arguments, Dockerfile, context, and the
  credentials file mode. 38 web tests. Browser walkthrough with 8 checks: confirm-gating, build,
  digest, Dockerfile and push in the log, no registry secret in the log, live log, and cancel.
- **Found and fixed:**
  - Rootless BuildKit fails on Ubuntu 23.10+ runners unless
    `kernel.apparmor_restrict_unprivileged_userns=0`; documented for self-hosters.
  - Cancel was reported before `buildctl` had stopped. The workflow now waits for activity
    cancellation, and heartbeats every 2 s.
  - The spec form rejected `.` (the repository root) as an output directory.
- **Not verified:** BuildKit locally (the dev sandbox's seccomp policy blocks the mounts it
  needs); GitHub-triggered builds against real github.com (simulated GitHub only, as in 3a).
