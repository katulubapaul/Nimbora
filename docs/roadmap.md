# Roadmap

Each phase gets a Kiro spec in `.kiro/specs/<phase>/` (requirements → design → tasks) before
implementation. A phase is complete when its spec's tasks are done, `make check` passes, and docs
are updated. Status is updated in this file.

| Phase | Scope | Status |
|---|---|---|
| 1 | Foundation and project structure | **Implemented** (`.kiro/specs/phase-1-foundation`) |
| 2 | Authentication, organizations, projects, environments, audit log | **Implemented** (`.kiro/specs/phase-2-identity-tenancy`) |
| 3 | 3a: GitHub App, uploads, detection, Temporal worker · 3b: builds · 3c: releases and deploys to a local Docker target · 3d: GitHub sign-in | **Implemented** (`.kiro/specs/phase-3-source-to-release`) |
| 4 | 4a: AWS connections · 4b: OpenTofu plans, proposals, approvals, VPC · 4c: ECS Fargate target · 4d: RDS, ElastiCache, S3/CloudFront, drift, destroy | **Implemented** (`.kiro/specs/phase-4-aws`); Redis deferred |
| 5 | 5a: variables and secrets · 5b: custom domains with HTTPS on AWS · 5c: logs and metrics · 5d: alerts · 5e: image scanning · 5f: costs and budgets | **Implemented** (`.kiro/specs/phase-5-operate`) |
| 6 | 6a: explanations of failed builds and deployments · 6b: environment assistant with proposals · 6c: more proposals, app sizes, auto-approval policy · 6d: organizations' own AI endpoints, build and plan tools | **Implemented** (`.kiro/specs/phase-6-ai`) |
| 7 | 7a: CLI and published OpenAPI · then Azure/GCP providers, plugins, policy-as-code, Helm chart, production hardening | **In progress** (`.kiro/specs/phase-7-expand`) |

## Phase 1: Foundation (done)

- Repository layout, contribution docs, steering files, architecture and security docs.
- FastAPI app skeleton: settings with production safety validation, JSON logging with redaction,
  request IDs, security headers, body size limit, trusted hosts, CORS, RFC 9457 errors.
- Async SQLAlchemy engine, Alembic configured (no domain tables yet), Redis client.
- `/healthz`, `/readyz`, `/api/v1/system/info`.
- Next.js app with Tailwind + shadcn/ui, typed and validated API client, system status page.
- Docker images (non-root) and Docker Compose for local development.
- CI: lint, types, import boundaries, tests against real Postgres and Redis, web build, audits.

## Phase 2: Identity and tenancy (done)

- Email + password accounts (Argon2id), sessions, org-scoped API tokens with scopes.
- Organizations, roles/permissions, invitations (link-based; no email sending yet),
  last-owner invariant.
- Projects and environments.
- Append-only audit log; Postgres RLS with a least-privilege app role.
- Auth rate limiting (fail closed). Web as backend-for-frontend (ADR-0005).
- Web: sign-up/in/out, organizations, projects, environments, members, invitations, API tokens,
  audit log, settings, Simple/Advanced mode.
- Deferred: GitHub sign-in (done in 3d), MFA, email verification and delivery, org deletion,
  instance admin role.

## Phase 3: Source to running release

- **3a (done):** GitHub App connection with hijack-resistant install flow, verified and
  deduplicated webhooks (push tracking), archive uploads, source snapshots, deterministic
  detection (Dockerfile, Node.js, Python, Go, static), editable and confirmable app spec,
  Temporal dev server and worker in Compose. GitHub calls are tested against a simulated GitHub,
  not yet against github.com (see `docs/integrations/github-app.md`).
- **3b (done):** image builds with rootless BuildKit on an isolated network, generated non-root
  Dockerfiles (Node, Python, Go, static) or the repository's own, authenticated bundled registry,
  capped live logs, cancellation, per-org concurrency limits, automatic builds on push.
- **3c (done):** immutable releases (pinned image digests), deploy and rollback workflows to the
  local Docker host through a separate deploy agent (the only component with the Docker socket),
  health-checked cutover with the previous release kept on failure, a bundled Caddy proxy serving
  `http://<env>.<project>.<org>.apps.localhost:8080`, one Docker network per organization,
  approvals by another admin for protected environments, teardown when environments or projects
  are deleted. Not yet: app environment variables and secrets (Phase 5), databases for apps
  (Phase 4), HTTPS and custom domains (Phase 5), zero-downtime for apps that fail health checks
  slowly, multi-host targets.
- **3d (done):** sign in and sign up with GitHub through the instance's GitHub App (PKCE,
  browser-bound state), explicit linking and unlinking in Settings, no automatic linking by
  email. Tested against the simulated GitHub, not yet against github.com.

## Phase 4: AWS

- **4a (done):** AWS connections through an IAM role with a Nimbora-generated external ID,
  CloudFormation template and trust policy, verification on the worker (including a check that
  the role refuses requests without the external ID). Tested against a simulated STS, not yet
  against AWS (see `docs/integrations/aws.md`).
- **4b (done):** OpenTofu runner on the worker (provider mirror only, minimal environment),
  plan → approval → apply of saved plans, destroy with typed confirmation, state in an S3 bucket
  in the customer account (lock file locking), one VPC per connection and region (public and
  private subnets, no NAT). Tested with real OpenTofu and the real AWS provider against moto,
  not yet against AWS.
- **4c (done):** environments on ECS Fargate behind a shared load balancer per network (one
  listener port each, HTTP only for now). Deployments copy the release image into ECR by digest,
  register a task definition, and wait for ECS's rollout; the circuit breaker rolls back failed
  releases. Tested against moto with real OpenTofu and a real registry, not yet against AWS.
- **4d (done):** PostgreSQL on RDS for apps on ECS: private, encrypted, 7-day backups, final
  snapshot on delete; AWS keeps the password in Secrets Manager and ECS injects it as
  `PGPASSWORD`. Tested against moto, not yet against AWS.
- **4e (done):** static sites on S3 + CloudFront (HTTPS on cloudfront.net, deploy and roll
  back by switching the origin path), drift detection (daily and on demand, reported, never
  auto-fixed). **Redis is deferred**: no emulator available here supports it, and it will not be
  shipped untested.

Planned for the whole phase:

- Cloud connections via IAM role + external ID; verification.
- Provider interfaces + AWS provider: ECS Fargate, App Runner, RDS, ElastiCache, S3, CloudFront,
  ALB, VPC, ACM, Route 53 as OpenTofu modules.
- Plan → proposal → approval → apply pipeline; drift detection; destroy with confirmation.

## Phase 5: Operate

- 5a (done): environment variables and write-only secrets, envelope-encrypted at rest,
  delivered to local containers and to ECS through Secrets Manager (ECS part tested against
  moto, not real AWS yet).
- 5b (done): custom domains with HTTPS for environments on AWS (ECS behind the load balancer,
  static sites on CloudFront), ACM certificates, DNS records shown to the user (tested against
  moto, not real AWS yet). Local Docker environments get custom domains later.
- 5c (done): app logs and metrics on each environment's page: Docker locally, CloudWatch on
  AWS (AWS part tested against moto, not real AWS yet). Read on demand, nothing stored.
- 5d (done): alert rules (down, CPU, memory, 5xx, response time) checked every minute, with
  email (members only) and signed webhooks (Slack-compatible) (AWS part tested against moto).
- 5e (done): Trivy scans of every built image and daily rescans of live releases; environments
  can refuse releases with critical vulnerabilities; CI scans Nimbora's OpenTofu modules.
- Metric history for local deployments; OpenTelemetry, Prometheus, Loki, Grafana for larger
  installs; more channels (PagerDuty, Teams).
- Route 53 automation; custom domains for local Docker environments (Caddy, ACME).
- 5f (done): daily AWS costs per environment from Cost Explorer (by the `nimbora-stack` tag),
  budgets and vulnerability alerts as alert rules (tested against moto's queued Cost Explorer
  results, not real billing data).
- Cost recommendations; splitting shared network costs; SBOMs and signatures (Phase 7).
- Cost data, budgets, recommendations.

## Phase 6: AI

- 6a (done): **Explain with AI** on failed builds and deployments. Bedrock or any
  OpenAI-compatible endpoint; off until the operator configures it and an admin turns it on;
  secrets removed before sending; the model has no tools. Tested against a fake provider, so
  the quality of real answers is not tested.

- 6b (done): an **assistant per environment** with a tool registry (`read` and `propose`). It
  reads status, releases, variables (no secret values), logs, metrics, alerts, scans, costs,
  and the database with the asker's permissions, and proposes variable changes, rollbacks, and
  database sizes. A person approves each proposal; the change then runs through the normal
  code and audit. Tested against a fake model with scripted tool calls, so how well real
  models use the tools is not tested.

- 6c (done): proposals for alert rules and app sizes; **app sizes** for environments on ECS
  (CPU and memory, 1–4 tasks); an organization policy, off by default, that lets low-risk
  proposals (alert rules, plain variables, rollbacks) apply without a person outside protected
  environments, audited as the assistant acting for the asker.

- 6d (done): organizations may use their **own OpenAI-compatible endpoint** (operator
  opt-in; URL and key sealed; public HTTPS only unless the operator allows private networks;
  no silent fallback). New read tools for builds, build logs, and infrastructure plans.

## Phase 7: Expand and harden

- 7a (done): the **`nimbora` CLI** (`apps/cli`) for builds, deployments, rollbacks, status,
  logs, and variables with an API token, and the **published OpenAPI document**
  (`docs/api/openapi.json`, checked in CI).
- v0.1.0 readiness (done): operator password reset (`python -m nimbora.admin`), an
  operations guide (keys, backup, restore, upgrade) with a tested backup and restore, a
  changelog, and a release workflow that publishes images to ghcr.io on a version tag.
- Azure and Google Cloud providers, public SDK, webhooks/plugins, policy-as-code.
- Helm chart, HA guide, backup/restore tooling, SBOM + image signing, external security review.
