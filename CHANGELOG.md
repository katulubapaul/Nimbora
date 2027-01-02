# Changelog

Nimbora follows [semantic versioning](https://semver.org). Before 1.0, minor versions may
include breaking changes; each is listed here with what to do. Upgrading is described in
[docs/operations.md](docs/operations.md).

## [0.1.0] - unreleased

The first preview release. It is suitable for trying Nimbora and for small teams that deploy
to a single Docker host. Features marked **experimental** were tested only against emulators
or fake services and have not been verified against the real service yet.

### Works, tested end to end in CI (real Docker Compose stack)
- Accounts, organizations, roles (owner, admin, developer, viewer), invitations, scoped and
  expiring API tokens, and an append-only audit log. Postgres row-level security keeps
  organizations apart.
- Source from an uploaded archive, app detection, and image builds with rootless BuildKit on
  an isolated network; built images run as a non-root user.
- Deploy, redeploy, and roll back on the local Docker host behind Caddy; protected
  environments need another admin's approval.
- Environment variables and write-only secrets (encrypted at rest).
- App logs and resource usage for local apps.
- Vulnerability scans of every built image (Trivy), with optional blocking of critical
  findings.
- The `nimbora` CLI (`apps/cli`) and the published OpenAPI document (`docs/api/openapi.json`).
- Operator password reset: `python -m nimbora.admin reset-password <email>`.

### Experimental
- **GitHub**: App installation, push-to-build, and sign-in with GitHub (tested against a
  simulated GitHub API).
- **AWS** (tested against moto with real OpenTofu; see the
  [checklist](docs/integrations/aws.md)): account connections through an IAM role,
  approved OpenTofu plans for networks, apps on ECS Fargate with sizes, PostgreSQL on RDS,
  static sites on S3 + CloudFront, custom domains with HTTPS, drift reports, CloudWatch logs
  and metrics, and costs and budgets from Cost Explorer.
- **Alerts**: rules on down, CPU, memory, 5xx, latency, cost, and vulnerabilities, delivered by
  email and signed webhooks.
- **AI** (tested with fake model servers; off by default): explanations of failed builds and
  deployments, an environment assistant that reads and proposes changes for a person to
  approve, an auto-approval policy for low-risk proposals, and organizations' own
  OpenAI-compatible endpoints.

### Known limitations
- No email sign-up verification, no "forgot password" email (an operator resets passwords),
  no multi-factor sign-in, and no instance-wide admin role.
- `NIMBORA_SECRETS_KEY` cannot be rotated, and secrets cannot be recovered without it.
- Redis on AWS, custom domains for local deployments, and metric history for local apps are
  not available.
- Single host only: no Helm chart or high-availability setup yet.
