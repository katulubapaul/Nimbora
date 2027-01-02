# Nimbora

Nimbora is an open-source (MIT), self-hostable control plane for deploying, operating, securing,
and scaling applications on cloud infrastructure you own. It is built for two audiences:

- **Simple Mode** for non-technical users and AI builders: guided, plain-language, safe defaults.
- **Advanced Mode** for developers, DevOps engineers, and cloud architects: full plans, diffs,
  policies, and history.

AI helps analyze projects, explain trade-offs, and propose changes. It never executes commands or
touches infrastructure directly: every change goes through validated workflows, permission
checks, policy enforcement, audit logging, and human approval for sensitive operations.

## Project status

**Early development. Phases 1–3 are complete: accounts (email or GitHub sign-in), organizations, roles,
projects, environments, API tokens, an audit log, GitHub App connection, archive uploads,
automatic detection of how an app should be built and run, container image builds with rootless
BuildKit, and deployments of those images to the local Docker host with rollbacks and approvals.
Phase 4 adds AWS (tested against emulators only), Phase 5a environment variables and
secrets, Phase 5b custom domains with HTTPS on AWS, Phase 5c logs and metrics, Phase 5d alerts, Phase 5e image scanning, and Phase 5f costs. Locally deployed apps are served over plain HTTP at `*.apps.localhost:8080`.**
See the [roadmap](docs/roadmap.md).

| Works today | Not built yet |
|---|---|
| Accounts (email + password or GitHub), sessions, org-scoped API tokens | MFA, email delivery |
| Organizations, roles (owner/admin/developer/viewer), invitation links | KMS-held secrets key and key rotation (Phase 7) |
| Container image builds (rootless BuildKit, bundled registry, live logs, builds on push) | Per-organization builders, restricted build egress |
| GitHub App connection, archive uploads, app detection (Node, Python, Go, Docker, static) | Verification against real GitHub (tested against a simulated GitHub so far) |
| Projects and environments; deploy, roll back, and approve releases on the local Docker host or AWS | Redis on AWS; custom domains for local deployments |
| Environment variables and write-only secrets (encrypted at rest; Secrets Manager on ECS) | |
| Custom domains with HTTPS on AWS (ACM certificates; you add the DNS records Nimbora shows) | Route 53 automation |
| App logs and metrics per environment (Docker locally, CloudWatch on AWS) | Metric history for local apps |
| Alerts on down, CPU, memory, 5xx, response time; email to members and signed webhooks | PagerDuty, Teams |
| Vulnerability scans of every built image (Trivy), optional blocking of critical findings | SBOMs, image signing (Phase 7) |
| AWS: account connections, approved OpenTofu plans for networks, apps on ECS Fargate, PostgreSQL on RDS, static sites on S3 + CloudFront, drift reports (tested against AWS emulators, not real AWS yet) | |
| Append-only audit log, Postgres row-level security, auth rate limits | |
| AWS costs per environment (Cost Explorer) and budget alerts | Cost recommendations |
| Simple and Advanced Mode UI, system status page, a `nimbora` CLI ([apps/cli](apps/cli)) and a published [OpenAPI document](docs/api/openapi.json) | Azure/GCP (Phase 7) |
| AI explanations of failed builds and deployments (opt-in; Bedrock, any OpenAI-compatible endpoint, or an organization's own endpoint) | |
| An assistant per environment that reads status, logs, metrics, alerts, scans, and costs, and proposes variable changes, rollbacks, alert rules, and app and database sizes that a person approves (or, for low-risk kinds, an organization policy) | |

## Quick start

Requirements: Docker with Compose v2.

```bash
cp deploy/compose/.env.example deploy/compose/.env
# Edit deploy/compose/.env and set POSTGRES_PASSWORD, NIMBORA_APP_DB_PASSWORD,
# NIMBORA_REGISTRY_PASSWORD, NIMBORA_DEPLOY_AGENT_TOKEN, and NIMBORA_SECRET_KEY to random values:
#   python3 -c "import secrets; print(secrets.token_urlsafe(48))"
# Optional, for app secrets: NIMBORA_SECRETS_KEY=$(openssl rand -base64 32)
docker compose -f deploy/compose/docker-compose.yml up -d --build
```

Builds use rootless BuildKit. On Ubuntu 23.10 and later, allow unprivileged user namespaces first:
`sudo sysctl -w kernel.apparmor_restrict_unprivileged_userns=0`.

Then open <http://localhost:3000> and create an account. To make the instance invitation-only
afterwards, set `NIMBORA_SIGNUP_ENABLED=false` and restart. The API is at <http://localhost:8000>
(`/healthz`, `/readyz`, `/api/v1/system/info`, interactive docs at `/api/v1/docs` outside production).
Deployed apps are served at `http://<environment>.<project>.<org>.apps.localhost:8080`.

The deploy agent mounts the Docker socket, which gives it root-equivalent access to the host.
It accepts only a few narrow operations from the worker; read the
[threat model](docs/security/threat-model.md) before running Nimbora on a shared host.

For working on the code without containers, see
[docs/development/getting-started.md](docs/development/getting-started.md).

## Repository layout

```
apps/api/        FastAPI modular monolith (Python 3.13, uv)
apps/web/        Next.js + TypeScript + Tailwind + shadcn/ui
deploy/compose/  Docker Compose stack
docs/            Requirements, architecture, data model, API contracts, security, ADRs, roadmap
.kiro/           Steering files and per-phase specs (requirements → design → tasks)
```

## Documentation

- [Product requirements](docs/product/requirements.md)
- [Architecture overview](docs/architecture/overview.md), [data model](docs/architecture/data-model.md),
  [API contracts](docs/architecture/api-contracts.md)
- [Connecting GitHub](docs/integrations/github-app.md), [connecting AWS](docs/integrations/aws.md)
- [Threat model](docs/security/threat-model.md), [security standards](docs/security/security-standards.md)
- [Architecture decision records](docs/adr/)
- [Roadmap](docs/roadmap.md)

## Contributing

See [CONTRIBUTING.md](CONTRIBUTING.md). Report vulnerabilities privately as described in
[SECURITY.md](SECURITY.md).

## License

[MIT](LICENSE)
