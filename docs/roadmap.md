# Roadmap

Each phase gets a Kiro spec in `.kiro/specs/<phase>/` (requirements → design → tasks) before
implementation. A phase is complete when its spec's tasks are done, `make check` passes, and docs
are updated. Status is updated in this file.

| Phase | Scope | Status |
|---|---|---|
| 1 | Foundation and project structure | **Implemented** (see `.kiro/specs/phase-1-foundation`) |
| 2 | Authentication, organizations, projects, environments, audit log | Not started |
| 3 | GitHub integration, application detection, builds, deployment workflows (Temporal) | Not started |
| 4 | AWS connection, OpenTofu provisioning, proposals/approvals, app management | Not started |
| 5 | Monitoring, logs, alerts, domains/HTTPS, security scanning, secrets, cost | Not started |
| 6 | AI assistant and agents (LangGraph, Bedrock), operational automation | Not started |
| 7 | Azure/GCP providers, CLI, plugins, policy-as-code, Helm chart, production hardening | Not started |

## Phase 1: Foundation (done in this iteration)

- Repository layout, contribution docs, steering files, architecture and security docs.
- FastAPI app skeleton: settings with production safety validation, JSON logging with redaction,
  request IDs, security headers, body size limit, trusted hosts, CORS, RFC 9457 errors.
- Async SQLAlchemy engine, Alembic configured (no domain tables yet), Redis client.
- `/healthz`, `/readyz`, `/api/v1/system/info`.
- Next.js app with Tailwind + shadcn/ui, typed and validated API client, system status page.
- Docker images (non-root) and Docker Compose for local development.
- CI: lint, types, import boundaries, tests against real Postgres and Redis, web build, audits.

## Phase 2: Identity and tenancy (next)

- Users, sessions, password + GitHub OIDC login, API tokens.
- Organizations, memberships, roles/permissions, authorization dependency.
- Projects and environments CRUD.
- Append-only audit events; Postgres RLS.
- Web: sign-in, org switcher, projects/environments pages, Simple/Advanced mode preference.
- Rate limiting (Redis), CSRF protection.

## Phase 3: Source to running release

- GitHub App integration, webhook verification, upload flow.
- Deterministic app detectors (Node, Python, Go, static, Dockerfile).
- Temporal server + worker; build workflow with BuildKit in isolated runners.
- Releases, deployments, rollback workflows (local Docker target for development, AWS in Phase 4).

## Phase 4: AWS

- Cloud connections via IAM role + external ID; verification.
- Provider interfaces + AWS provider: ECS Fargate, App Runner, RDS, ElastiCache, S3, CloudFront,
  ALB, VPC, ACM, Route 53 as OpenTofu modules.
- Plan → proposal → approval → apply pipeline; drift detection; destroy with confirmation.

## Phase 5: Operate

- Logs/metrics (OpenTelemetry, Prometheus, Loki, Grafana), alerts and notifications.
- Domains, DNS, certificates.
- Image/dependency/IaC scanning; secrets management with envelope encryption.
- Cost data, budgets, recommendations.

## Phase 6: AI

- Model provider abstraction (Bedrock first), tool registry with read/propose classes.
- Assistant plus deployment, infrastructure, security, troubleshooting, and cost agents.
- Redaction, AI opt-out, conversation audit.

## Phase 7: Expand and harden

- Azure and Google Cloud providers, CLI, public SDK, webhooks/plugins, policy-as-code.
- Helm chart, HA guide, backup/restore tooling, SBOM + image signing, external security review.
