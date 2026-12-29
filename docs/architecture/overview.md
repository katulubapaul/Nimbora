# Nimbora architecture overview

Status: draft v0.1. Decisions are recorded as ADRs in `docs/adr/`.

## 1. System context

```
                    ┌──────────────────────── User's environment ────────────────────────┐
  Browser ──HTTPS──▶│  Web (Next.js)  ──▶  API (FastAPI modular monolith)                 │
  CLI ─────HTTPS──▶ │                        │        │          │                         │
  GitHub ─webhook─▶ │                        ▼        ▼          ▼                         │
                    │                   PostgreSQL  Redis   Temporal ◀── Workers            │
                    │                                           │      (build, tofu, ops)   │
                    │                                           ▼                          │
                    │                    Isolated runners: BuildKit, OpenTofu               │
                    └───────────────────────────────────────────┼──────────────────────────┘
                                                                │ assume-role (STS)
                                                                ▼
                                                 User's cloud accounts (AWS first)
```

Nimbora is a **control plane**. User workloads never run inside Nimbora's own processes; they
run in the user's cloud accounts or, for the local target (Phase 3c), as separate containers on
the Docker host next to Nimbora. Nimbora stores metadata, plans, release history, and encrypted secrets.

## 2. Deployable units

Kept deliberately small (ADR-0001):

| Unit | Purpose | Scales by |
|---|---|---|
| `web` | Next.js UI. Talks only to the API. | Replicas |
| `api` | FastAPI app: auth, domain modules, webhooks, workflow starts. Stateless. | Replicas |
| `worker` | Temporal worker process (same Python codebase) running activities. Phase 3+. | Replicas / task queues |
| `runner` | Ephemeral, sandboxed containers for BuildKit builds and OpenTofu runs. Phase 3+. | Per job |
| `agent` | Deploy agent for the local Docker target (`python -m nimbora.agent`, same image). The only component with the Docker socket. Reachable only by the worker; imports only `nimbora.core`. Phase 3c. | One per Docker host |
| `caddy` | Reverse proxy for deployed apps; routes are managed by the agent through Caddy's admin API on a private network. Phase 3c. | One per Docker host |
| Postgres, Redis, Temporal | Backing services. | Managed or self-hosted |

`api` and `worker` are the **same Python package** with different entry points. That keeps one
codebase and one set of module boundaries while letting long-running work scale independently.

## 3. Backend module map (modular monolith)

```
nimbora.core            config, logging, errors, middleware, db, redis, security primitives
nimbora.modules.system  health, readiness, build info                          (Phase 1)
nimbora.modules.identity users, sessions, API tokens, OIDC                     (Phase 2)
nimbora.modules.orgs    organizations, memberships, roles, permissions         (Phase 2)
nimbora.modules.projects projects, environments, env config                    (Phase 2)
nimbora.modules.audit   append-only audit events                               (Phase 2)
nimbora.modules.sources GitHub App, uploads, webhooks                          (Phase 3)
nimbora.modules.detection app analyzers (deterministic first)                  (Phase 3)
nimbora.modules.builds  build workflows, image registry                        (Phase 3)
nimbora.modules.deployments releases, deploy/rollback workflows                (Phase 3)
nimbora.modules.providers provider interfaces + aws/ (azure/, gcp/ later)       (Phase 4)
nimbora.modules.infra   plans, OpenTofu runs, state, drift                     (Phase 4)
nimbora.modules.secrets envelope-encrypted secrets, sync to cloud stores       (Phase 5)
nimbora.modules.observability logs/metrics queries, alerts                     (Phase 5)
nimbora.modules.domains domains, DNS, certificates                             (Phase 5)
nimbora.modules.security scans, findings                                       (Phase 5)
nimbora.modules.cost    cost data, budgets, recommendations                    (Phase 5)
nimbora.modules.approvals proposals, approvals, policy evaluation              (Phase 4–6)
nimbora.modules.ai      model providers, agents, tools                         (Phase 6)
```

Boundaries are enforced with `import-linter` contracts in `apps/api/pyproject.toml`.

## 4. Key flows

### 4.1 Change execution pipeline (applies to humans and AI alike)

```
Request (UI/CLI/API/Agent)
  → AuthN (session/token) → AuthZ (permission for org/project/env)
  → Validate input (Pydantic) → Create Proposal (desired change + plan)
  → Policy evaluation (org guardrails, cost limits, risk level)
  → Approval (required if risk ≥ threshold or policy says so)
  → Temporal workflow (idempotent activities, retries, timeouts)
  → Audit events at each transition → Notifications
```

There is no shortcut path. Simple Mode auto-fills choices, but approvals and policies still apply.

### 4.2 Deploy from GitHub (Phase 3–4)

1. GitHub webhook → `sources` verifies HMAC signature, stores event, enqueues.
2. `detection` analyzes repository at a commit in a sandboxed runner (read-only token).
3. `builds` starts a BuildKit job in an isolated runner; pushes image to the user's registry.
4. `deployments` creates a release (immutable: image digest + config version + infra version).
5. `infra` computes the OpenTofu plan via the provider; if it changes infra, approval may be needed.
6. Workflow applies, waits for health checks, shifts traffic, and marks the release live; on
   failure, it rolls back automatically to the previous live release.

Phase 3c implements steps 4 and 6 for the local Docker target: the `DeployRelease` workflow asks
the agent to pull the pinned digest, start a new container on the org's network, and wait for
HTTP; only then does it point the environment's Caddy route at the new container and remove
older ones. If the new container fails, the route never moves, so the previous release keeps
serving. Protected environments wait in `pending_approval` until a different admin or owner
approves.

### 4.3 AI agents (Phase 6)

```
User prompt → Agent graph (LangGraph) → Tool call (typed schema)
   → Tool gateway: authz as invoking user, rate limit, redact secrets, audit
   → Read tools: return data;  Write tools: create Proposal only (never execute)
```

Agents have no shell, no cloud credentials, and no direct DB access. Model calls go through the
`ModelProvider` interface; orgs can disable AI or bring their own provider.

## 5. Cloud provider abstraction

Provider-neutral interfaces (Python `Protocol`s) in `nimbora.modules.providers.base`:

- `CredentialBroker`: obtain short-lived credentials for an account connection (AWS STS AssumeRole
  with external ID; Azure workload identity; GCP workload identity federation).
- `ComputeTarget`: map a release + service spec to an OpenTofu module set and runtime operations
  (deploy, scale, restart, status).
- `DatabaseOffering`, `CacheOffering`, `ObjectStorage`, `DnsProvider`, `CertificateProvider`.
- `CostSource`: actual + forecast cost by tag.
- `TelemetrySource`: logs/metrics query adapters.

The core stores provider-neutral resource specs (e.g. `service`, `postgres`, `bucket`) and lets
each provider translate them. Provider-specific options live in a typed `provider_options` blob
validated by the provider's schema.

## 6. Data and state

- PostgreSQL is the source of truth for all metadata (see `data-model.md`).
- OpenTofu state is stored in the **user's** cloud (e.g. S3 + DynamoDB lock in their account),
  not in Nimbora's database, so users can walk away with their infrastructure.
- Redis: rate limits, short-lived caches, session revocation lists. Losing Redis must not lose data.
- Temporal: workflow history (deploys, builds, provisioning).

## 7. Security architecture (summary)

See `docs/security/threat-model.md` and `security-standards.md`.

- AuthN: the API accepts hashed bearer tokens only (sessions and API tokens). The web app is a
  backend-for-frontend that keeps the session token in an HttpOnly cookie (ADR-0005).
- AuthZ: role → permission mapping, checked by the `require()` dependency on every org route;
  services always scope by `org_id`; Postgres RLS (with a least-privilege DB role) as a second
  line of defense.
- Secrets: envelope encryption. A key-encryption key (KEK) from a KMS (AWS KMS, or a local key
  file for development) wraps per-org data keys.
- Runners: no access to Nimbora's DB or KEK; receive only the short-lived credentials and inputs
  for their single job.

## 8. Deployment of Nimbora itself

- **Local / single host**: Docker Compose (`deploy/compose`): Postgres, Valkey, Temporal, API,
  worker, web, rootless BuildKit and a registry (3b), and the deploy agent and Caddy (3c).
- **Production self-host**: same containers on a VM, ECS, or Kubernetes (Helm chart in Phase 7).
  Kubernetes is never required.
