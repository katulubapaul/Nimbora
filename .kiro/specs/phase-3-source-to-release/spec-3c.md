# Phase 3c: Releases and deployments (local Docker target)

## Decisions taken for this increment (change via spec update)

| Question | Decision |
|---|---|
| How Nimbora controls the Docker host | A separate **deploy agent** (`python -m nimbora.agent`) is the only process with the Docker socket. It exposes a narrow, token-authenticated HTTP API with no generic container operations. The worker never sees the socket. |
| How apps are reached | A bundled **Caddy** reverse proxy. Each environment gets `http://<env>.<project>.<org>.<apps_domain>:<port>`, default `apps.localhost:8080` (browsers resolve `*.localhost` to 127.0.0.1). |
| Tenant isolation between apps | One Docker network per organization. Caddy and the agent join it; apps of different organizations cannot reach each other. |
| GitHub sign-in | Moves to its own increment (3d). This increment is about getting releases running safely. |

## Requirements

### R1: Releases
1. Deploying a succeeded build to an environment creates an **immutable release**: per-environment
   version number, build, image reference, digest, and runtime port.
2. Releases are listed per environment, newest first.

### R2: Deployments and rollbacks
1. Members with `deployment:write` can deploy a succeeded build of the project, or roll back by
   redeploying an earlier release of the same environment.
2. Each deployment runs as a Temporal workflow:
   1. start a new container from the release image, pinned by digest;
   2. wait for it to answer HTTP;
   3. switch the proxy route to it;
   4. remove the environment's other containers.

   If any step before the switch fails, the new container is removed and the previous release
   keeps serving.
3. Only one deployment per environment runs at a time; others answer `409`.
4. Environment status shows the live release, its URL, and the last deployment.

### R3: Approvals for protected environments
1. Deployments to protected environments wait in `pending_approval`.
2. Members with `deployment:approve` (admin, owner) approve or reject them. The requester cannot
   approve their own deployment. `deployment:approve` cannot be granted to API tokens.
3. Approval, rejection, and every state change are audited.

### R4: Deploy agent safety
1. Every request needs `Authorization: Bearer <NIMBORA_DEPLOY_AGENT_TOKEN>`, compared in constant time.
2. **Images:** only images under the configured registry prefix, pinned by `@sha256:` digest. The
   agent refuses images whose configured user is empty, `root`, or `0`.
3. **Containers** always get the same hardened configuration:
   - not privileged; all capabilities dropped; `no-new-privileges`;
   - no bind mounts or volumes, no host network, PID, or IPC namespace;
   - memory, CPU, and PID limits; `/tmp` as tmpfs;
   - attached only to the organization's network.
4. The agent manages only containers it labelled (`nimbora.managed=true`). Names and labels are
   derived from validated IDs.
5. The Caddy admin API is reachable only on a private network shared with the agent.
6. The agent listens only on its address on the private network it shares with the worker, so
   apps on the org networks it joins cannot reach it.

### R5: Cleanup
1. Deleting an environment or project stops its containers and removes its route through a
   teardown workflow. The deletion itself is audited (`environment.delete`, `project.delete`).

### R6: Web
1. On the project page, each environment shows its live release, URL, and status, plus a
   "Deploy" form (pick a succeeded build), the release list with "Roll back to this", and
   pending approvals with Approve and Reject.

## Design summary

- **Module:** `nimbora.modules.deployments`, layered above `builds`. Tables (migration 0004, RLS):
  - `releases`: unique (`environment_id`, `version`);
  - `deployments`: `status` is one of `pending_approval`, `queued`, `running`, `succeeded`,
    `failed`, `rejected`, `canceled`;
  - `environment_runtime`: one row per environment with the live release and deployment, URL,
    and container.
- **Environment deletion hooks:** `nimbora.core.events` is a small in-process registry. The
  projects module emits `environment.deleting` / `project.deleting`, and the deployments module
  registers handlers that start teardown workflows. This keeps lower modules from importing
  higher ones.
- **Agent:** `nimbora.agent` (FastAPI app plus a Docker Engine API client over the unix socket
  with httpx). It translates the build registry host to the pull host
  (`registry:5000` → `127.0.0.1:5000`) and sends `X-Registry-Auth` for pulls. Routes are managed
  through the Caddy admin API with one route `@id` per environment.
- **Verification:**
  - Locally: the agent runs against a simulated Docker Engine API that enforces the same request
    shapes, a real Caddy binary, and real HTTP health checks. The workflow runs against real
    Postgres, Redis, and Temporal.
  - In CI: the full Compose stack deploys a built image, serves it through Caddy, then
    redeploys, rolls back, and tears down.

## Tasks

- [x] 1. Settings, permissions (`deployment:write`, `deployment:approve`), `nimbora.core.events`.
- [x] 2. Migration 0004 with RLS; models; `alembic check` clean (`test_dependencies.py`).
- [x] 3. Deploy agent: Docker client, Caddy client, policy, routes. Unit tests against the
  simulated Docker API and a real Caddy (`tests/unit/test_agent.py`, 17 tests).
- [x] 4. Deployments module: service, router, `DeployRelease` and `TeardownEnvironments`
  workflows, agent client. Integration tests (`tests/integration/test_deployments.py`, 7 tests)
  cover deploy, redeploy, rollback, failure keeping the previous release, approvals (self,
  developer, admin, reject, audit), tokens, environment deletion teardown, validation and
  cross-org isolation, and the unconfigured `503`.
- [x] 5. Web: Zod schemas, server actions, environment section with deploy form, releases with
  rollback, pending approvals; `deployment:approve` excluded from token scopes.
- [x] 6. Compose: `agent` and `caddy` services, `deploy` and `proxy-admin` networks with fixed
  addresses, committed Caddy base config (checked against `base_config` by a unit test).
- [x] 7. CI: Caddy installed (pinned, SHA-512 verified) for the API job; the Compose smoke test
  deploys, redeploys, rolls back, checks container hardening and network isolation from inside a
  deployed app, and tears down.
- [x] 8. Docs: roadmap, README, architecture overview, API contracts, data model, threat model
  (T-26 to T-30), security standards, configuration reference.

## Verification notes

- The simulated Docker Engine API runs each "container" as a real HTTP server on its own
  loopback address. Test apps listen on a free port because this development sandbox already
  has a listener on 8080.
- The first CI run against real Docker found that container names (`nimbora-app-<env>-<deployment>`,
  85 characters) are not resolvable DNS labels, so health checks never reached the app. Names are
  now `nimbora-app-<deployment hex>` (44 characters), the simulated Docker API rejects names over
  63 characters, and routing checks the environment label instead of the name.
- Real Docker could not run in the development sandbox. The Compose smoke test in CI is the
  check against a real Docker daemon, real Caddy, and the real registry.
