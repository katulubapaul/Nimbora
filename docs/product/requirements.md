# Nimbora product requirements

Status: draft v0.1. Requirements use EARS phrasing ("WHEN … THE SYSTEM SHALL …").
Each requirement has an ID and the roadmap phase in which it is delivered.

## 1. Goals and non-goals

### Goals

- Let a user go from a Git repository (or uploaded project) to a running, monitored, secured
  application in their own cloud account, with every change reviewable before it happens.
- Serve two audiences through one platform: **Simple Mode** (guided, plain language) and
  **Advanced Mode** (full control and visibility).
- Be genuinely open source and self-hostable, with a provider abstraction that makes AWS, Azure,
  Google Cloud, and others possible without rewriting the core.
- Use AI to analyze, explain, recommend, and troubleshoot, without giving AI the ability to act
  outside validated, audited, permission-checked workflows.

### Non-goals (for v1)

- Being a hosted multi-tenant SaaS operated by the project. (Self-hosting is the primary model;
  the architecture must still be safe for multi-tenant operation.)
- Replacing Kubernetes or Terraform/OpenTofu ecosystems. Nimbora generates and runs OpenTofu; it
  does not invent its own IaC language.
- Supporting every runtime and cloud service. v1 covers common web workloads.

## 2. Personas

| Persona | Mode | Needs |
|---|---|---|
| AI builder / non-technical founder | Simple | "Put my app online", clear costs, safe defaults, plain-language errors |
| Application developer | Simple/Advanced | Git push to deploy, previews, logs, env vars, rollbacks |
| DevOps / platform engineer | Advanced | Plans and diffs, policies, approvals, multi-environment, audit |
| Cloud architect | Advanced | Multi-account/multi-cloud, networking, cost governance |
| Self-hosting operator | — | Simple install, upgrades, backups, observability of Nimbora itself |

## 3. Functional requirements

### 3.1 Platform foundation (Phase 1)

- **FR-001** THE SYSTEM SHALL expose a versioned HTTP API under `/api/v1`.
- **FR-002** THE SYSTEM SHALL expose a liveness endpoint that does not depend on external services
  and a readiness endpoint that reports the status of PostgreSQL and Redis.
- **FR-003** WHEN any error occurs, THE SYSTEM SHALL return an RFC 9457 problem-details response
  without stack traces or internal details.
- **FR-004** THE SYSTEM SHALL attach a request ID to every request, return it in the
  `X-Request-ID` header, and include it in all log lines for that request.
- **FR-005** THE SYSTEM SHALL refuse to start in production mode with insecure configuration
  (missing/weak secret key, debug enabled, wildcard CORS, wildcard trusted hosts).
- **FR-006** THE SYSTEM SHALL be runnable locally and on a single host with Docker Compose.

### 3.2 Identity, organizations, projects, environments (Phase 2)

- **FR-101** Users SHALL be able to sign up and sign in with email + password (Argon2id hashed),
  and via OIDC (GitHub first). Self-hosters SHALL be able to disable public sign-up.
- **FR-102** THE SYSTEM SHALL support organizations with memberships and roles
  (`owner`, `admin`, `developer`, `viewer`) and fine-grained permissions derived from roles.
- **FR-103** Organizations SHALL contain projects; projects SHALL contain environments
  (e.g. `production`, `staging`, `preview-*`).
- **FR-104** THE SYSTEM SHALL issue scoped, expiring, revocable API tokens for CLI and automation.
- **FR-105** WHEN a user requests a resource belonging to an organization they are not a member
  of, THE SYSTEM SHALL respond `404` (not `403`) to avoid disclosing existence.
- **FR-106** THE SYSTEM SHALL record an append-only audit event for every state-changing action.
- **FR-107** Users SHALL be able to choose Simple or Advanced Mode as a per-user preference.

### 3.3 Source integration, detection, builds, deployment (Phase 3)

- **FR-201** Users SHALL connect GitHub via a GitHub App installation (least-privilege, per-repo
  access) or upload a project archive.
- **FR-202** WHEN a repository is connected, THE SYSTEM SHALL detect the application type
  (framework, runtime, build command, start command, port, required services) using deterministic
  detectors first, and AI only to explain or fill gaps; the result SHALL be editable by the user.
- **FR-203** THE SYSTEM SHALL build container images with BuildKit in an isolated, resource-limited
  builder without access to Nimbora's own credentials, and store images in the user's registry.
- **FR-204** THE SYSTEM SHALL create preview environments for pull requests when enabled.
- **FR-205** Each deployment SHALL produce an immutable release; users SHALL be able to roll back
  to any previous healthy release.
- **FR-206** Deployments SHALL run as Temporal workflows with visible step status and logs.

### 3.4 AWS infrastructure and application management (Phase 4)

- **FR-301** Users SHALL connect an AWS account via IAM role assumption with an external ID.
  Nimbora SHALL provide the CloudFormation/OpenTofu snippet that creates the least-privilege role.
- **FR-302** THE SYSTEM SHALL generate an infrastructure plan (OpenTofu) from the detected app and
  user choices, show the plan diff and estimated monthly cost, and require approval before apply.
- **FR-303** Supported AWS targets in v1: ECS on Fargate (default), App Runner (simple), RDS
  PostgreSQL, ElastiCache Redis, S3, CloudFront, ALB, VPC networking, ACM, Route 53.
- **FR-304** THE SYSTEM SHALL detect drift between the stored state and real infrastructure.
- **FR-305** Destroy operations SHALL require explicit typed confirmation and approval.

### 3.5 Observability, domains, security, cost (Phase 5)

- **FR-401** Users SHALL see application logs, metrics (requests, latency, errors, CPU, memory),
  and deployment events per environment.
- **FR-402** Users SHALL define alert rules and notification channels (email, Slack, webhook).
- **FR-403** Users SHALL attach custom domains with automatic DNS validation and HTTPS.
- **FR-404** THE SYSTEM SHALL scan images and dependencies for known vulnerabilities and IaC for
  misconfigurations, and show results per release.
- **FR-405** Users SHALL manage environment secrets; secrets SHALL be envelope-encrypted at rest
  and delivered to workloads via the cloud's secret store, never via plaintext env in IaC state.
- **FR-406** THE SYSTEM SHALL show actual and forecast cost per project/environment, support
  budgets with alerts, and recommend optimizations.

### 3.6 AI agents and operational automation (Phase 6)

- **FR-501** THE SYSTEM SHALL provide an assistant and specialized agents (deployment,
  infrastructure, security, troubleshooting, cost) through a model-provider abstraction
  (AWS Bedrock first; OpenAI-compatible and local models later).
- **FR-502** Agents SHALL act only through registered tools that call Nimbora services with the
  invoking user's permissions. Agents SHALL NOT have shell access, raw cloud credentials, or
  network egress beyond the model provider.
- **FR-503** Any agent-proposed change SHALL be a proposal object that goes through the same
  policy checks, approvals, workflows, and audit trail as a human-initiated change.
- **FR-504** Organizations SHALL be able to disable AI entirely or choose their own model provider.
- **FR-505** THE SYSTEM SHALL redact secrets from any context sent to a model provider.

### 3.7 Multi-cloud, API, CLI, extensibility (Phase 7)

- **FR-601** Provider plugins for Azure and Google Cloud implement the same provider interfaces.
- **FR-602** A CLI (`nimbora`) and published OpenAPI spec cover all user-facing operations.
- **FR-603** Webhooks and an integration interface allow third-party extensions.
- **FR-604** Policy-as-code (OPA/Rego or equivalent) for org-level guardrails.

## 4. Non-functional requirements

- **NFR-01 Security**: see `docs/security/security-standards.md`. OWASP ASVS L2 as the target.
- **NFR-02 Tenant isolation**: no API path returns data across organizations; enforced in the
  repository layer and with Postgres row-level security.
- **NFR-03 Reliability**: workflows are idempotent and resumable; control-plane restarts do not
  lose in-flight deployments.
- **NFR-04 Performance**: p95 < 300 ms for read API calls at 100 rps on a 2 vCPU / 4 GB host.
- **NFR-05 Self-hosting**: single-host install with Docker Compose in < 15 minutes; documented
  backup/restore and upgrade path.
- **NFR-06 Accessibility**: WCAG 2.2 AA for the web UI.
- **NFR-07 Observability of Nimbora itself**: structured logs, health endpoints, metrics, traces.
- **NFR-08 Maintainability**: modular monolith with enforced import boundaries, typed code,
  > 80% line coverage on service/domain code.
- **NFR-09 Honesty**: no UI or API surface claims a capability that is not implemented.
