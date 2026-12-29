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

**Early development. Phase 1 (foundation) is complete; nothing user-facing beyond a system status
page works yet.** See the [roadmap](docs/roadmap.md).

| Works today (Phase 1) | Not built yet |
|---|---|
| API skeleton with health/readiness, RFC 9457 errors, request IDs, security headers, body limits, trusted hosts, production config checks, redacted JSON logs | Sign-in, organizations, projects (Phase 2) |
| Async Postgres + Alembic tooling, Redis/Valkey client | GitHub integration, builds, deployments (Phase 3) |
| Next.js UI shell with live system status and strict nonce-based CSP | AWS provisioning (Phase 4) |
| Docker images, Docker Compose stack, CI | Monitoring, domains, scanning, cost (Phase 5), AI agents (Phase 6), Azure/GCP (Phase 7) |

## Quick start

Requirements: Docker with Compose v2.

```bash
cp deploy/compose/.env.example deploy/compose/.env
# Edit deploy/compose/.env and set POSTGRES_PASSWORD and NIMBORA_SECRET_KEY to random values:
#   python3 -c "import secrets; print(secrets.token_urlsafe(48))"
docker compose -f deploy/compose/docker-compose.yml up -d --build
```

Then open <http://localhost:3000/status>. The API is at <http://localhost:8000>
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
