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

**Early development. Phases 1–2 and 3a are complete: accounts, organizations, roles, projects,
environments, API tokens, an audit log, GitHub App connection, archive uploads, and automatic
detection of how an app should be built and run. Nothing is built or deployed yet (Phase 3b–3c).**
See the [roadmap](docs/roadmap.md).

| Works today | Not built yet |
|---|---|
| Accounts (email + password), sessions, org-scoped API tokens | GitHub sign-in, MFA, email delivery |
| Organizations, roles (owner/admin/developer/viewer), invitation links | Builds (3b), releases and deployments (3c) |
| GitHub App connection, archive uploads, app detection (Node, Python, Go, Docker, static) | Verification against real GitHub (tested against a simulated GitHub so far) |
| Projects and environments | AWS provisioning (Phase 4) |
| Append-only audit log, Postgres row-level security, auth rate limits | Monitoring, domains, scanning, secrets, cost (Phase 5) |
| Simple and Advanced Mode UI, system status page | AI agents (Phase 6), Azure/GCP, CLI (Phase 7) |

## Quick start

Requirements: Docker with Compose v2.

```bash
cp deploy/compose/.env.example deploy/compose/.env
# Edit deploy/compose/.env and set POSTGRES_PASSWORD, NIMBORA_APP_DB_PASSWORD, and
# NIMBORA_SECRET_KEY to random values:
#   python3 -c "import secrets; print(secrets.token_urlsafe(48))"
docker compose -f deploy/compose/docker-compose.yml up -d --build
```

Then open <http://localhost:3000> and create an account. To make the instance invitation-only
afterwards, set `NIMBORA_SIGNUP_ENABLED=false` and restart. The API is at <http://localhost:8000>
(`/healthz`, `/readyz`, `/api/v1/system/info`, interactive docs at `/api/v1/docs` outside production).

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
- [Threat model](docs/security/threat-model.md), [security standards](docs/security/security-standards.md)
- [Architecture decision records](docs/adr/)
- [Roadmap](docs/roadmap.md)

## Contributing

See [CONTRIBUTING.md](CONTRIBUTING.md). Report vulnerabilities privately as described in
[SECURITY.md](SECURITY.md).

## License

[MIT](LICENSE)
