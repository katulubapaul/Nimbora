# Security standards

Target: OWASP ASVS 4.0 Level 2 for the control plane. These are rules for contributors; CI
enforces what it can.

## 1. Configuration

- All configuration via environment variables with the `NIMBORA_` prefix, validated at startup.
- In `production`, the API refuses to start unless: `NIMBORA_SECRET_KEY` ≥ 32 chars and not a
  known default, `NIMBORA_DEBUG=false`, CORS origins are explicit (no `*`), trusted hosts are
  explicit (no `*`).
- Secrets in settings are `SecretStr` and never appear in `repr`, logs, or error messages.

## 2. Authentication (implemented in Phase 2)

- Passwords: Argon2id (`argon2-cffi` defaults), 12–128 characters, not equal to the email.
  Hashing runs off the event loop with at most 4 concurrent hashes. Unknown emails are verified
  against a dummy hash so timing does not reveal which accounts exist. (A breached-password check
  is not implemented yet.)
- Session tokens, API tokens, invitation tokens: 256-bit random with type prefixes, stored as
  SHA-256 hashes, shown once.
- The API accepts bearer tokens only (ADR-0005). The web stores the session token in an
  `HttpOnly`, `SameSite=Lax`, `Secure`, `__Host-`-prefixed cookie (`Secure` can be disabled only
  via `NIMBORA_COOKIE_SECURE=false` for plain-HTTP, non-localhost setups).
- New session on every login; password change revokes all other sessions. Idle timeout 7 days,
  absolute 30 days (configurable).
- Rate limits (Redis, fail closed with `503`): login 10/15 min per email and 50 per IP; sign-up
  10/h per IP; password change 10/15 min per user.
- Known trade-off: sign-up returns `409` for an existing email, which reveals that the account
  exists. Rate limits bound enumeration; email verification (planned) will remove it.

- Sign in with GitHub (Phase 3d): OAuth web flow through the instance's GitHub App with a
  browser-bound single-use state and PKCE S256. Only GitHub's verified primary email is used
  for new accounts, and an existing account is never linked automatically.

## 3. Authorization

- Deny by default. Each route declares a permission via a dependency, e.g.
  `Depends(require("project:write"))`.
- Tenancy comes from the path and membership, never from client-supplied body fields.
- Repository methods take `org_id` as a required argument and always filter by it.
- Postgres RLS (`FORCE`) on `projects`, `environments`, `audit_events`, keyed on a
  transaction-local setting. The API connects as a role that is neither superuser nor
  `BYPASSRLS`; the integration suite runs as such a role.
- The application role has only `SELECT, INSERT` on `audit_events`.
- Non-members receive `404`. Members lacking permission receive `403`.
- Approvals are human: `deployment:approve` cannot be granted to API tokens, and nobody can
  approve their own request.

## 4. Input and output

- Validate all inputs with Pydantic (API) and zod (web). Bound string lengths and list sizes.
- Request body size limit (default 1 MiB; larger only on specific upload routes).
- Parameterized SQL only (SQLAlchemy). No string-built SQL.
- Never `subprocess` with `shell=True`. Commands are built from fixed argument lists; user values
  only as separate arguments after validation. (Ruff rule `S` enforces part of this.)
- Errors: RFC 9457 problem details. Unhandled exceptions return a generic `internal-error` with
  the request ID; details go to logs only.

## 5. Transport and headers

- TLS terminated at the reverse proxy in self-hosted setups; HSTS enabled in production.
- API sets: `X-Content-Type-Options: nosniff`, `X-Frame-Options: DENY`,
  `Referrer-Policy: no-referrer`, `Cross-Origin-Opener-Policy: same-origin`,
  `Content-Security-Policy: default-src 'none'; frame-ancestors 'none'`,
  `Permissions-Policy` minimal, `Cache-Control: no-store` on API responses.
- Web sets a CSP appropriate for Next.js, `frame-ancestors 'none'`, and the same basic headers.
- Apps on AWS with custom domains (Phase 5b): HTTPS with ACM certificates, policy
  `ELBSecurityPolicy-TLS13-1-2-2021-06` on load balancers and `TLSv1.2_2021` on CloudFront,
  HTTP redirected to HTTPS. Names attach only after ACM issued a certificate for them.

## 6. Secrets management (Phase 5a, implemented)

- Envelope encryption: AES-256-GCM with random 96-bit nonces. One data key per organization,
  wrapped by the instance key `NIMBORA_SECRETS_KEY` (32 bytes, base64). Associated data binds
  each ciphertext to `org_id`, `environment_id`, and the variable name, and each wrapped data
  key to its organization, so copying ciphertext between rows or orgs fails to decrypt.
  The data key row records which instance key wrapped it; a different key is refused with a
  clear message instead of producing garbage. A KMS-held instance key and rotation are Phase 7.
- Secrets are write-only: the API and UI never return their values, audit events record only
  names, request validation errors never echo input (API and deploy agent), and the web app
  never refills a variable's value into a form after an error.
- Only the worker decrypts (`nimbora.modules.variables.runtime`, banned on the API side by an
  import-linter contract), at deployment time.
- Local Docker: the worker passes values to the deploy agent, which validates names and sizes
  again and sets them as container environment. Anyone with root or Docker access on the host
  can read them, as with any container environment.
- ECS: the worker writes secrets to one Secrets Manager secret per environment
  (`nimbora/<environment id>/app`) encrypted with the connection's KMS key, through the AWS
  API, never through OpenTofu, so plaintext never enters state. Task definitions reference
  exact secret versions; ECS injects the values at task start. Nimbora's role can write these
  secrets but not read them back.

## 7. Logging and audit

App logs (Phase 5c) are read on demand and never stored by Nimbora: the worker writes each read
to the artifact store, the API returns and deletes it. Reading them needs `logs:read`.


- Structured JSON logs with request ID. A redaction processor masks keys matching
  `password|secret|token|authorization|cookie|api_key|private_key|credential` (case-insensitive).
- Audit events for all state changes and all authorization denials on sensitive operations.

## 7a. Outbound requests (Phase 5d)

- Only the worker makes requests to user-chosen destinations (alert webhooks).
- HTTPS only; all resolved addresses must be public; connect to the checked address with SNI
  and certificate checks for the original name; no redirects; short timeouts; capped reads.
  `WEBHOOK_ALLOW_PRIVATE_NETWORKS` exists for self-hosted receivers and is off by default.
- Email only to organization members, through the operator's SMTP server with STARTTLS or TLS
  (enforced in production).

## 8. Execution isolation

- Repository code runs only inside rootless BuildKit (Phase 3b). Builds run on a separate
  network with CPU, memory, PID, and time limits, and no host Docker socket. The worker sends the
  build context; nothing from the context runs on Nimbora hosts.
- Generated images run as non-root users. Generated Dockerfiles never interpolate values
  outside JSON exec-form strings.
- Only the deploy agent (Phase 3c) holds the Docker socket. It builds every container
  configuration itself (digest-pinned images from the Nimbora registry, non-root, all
  capabilities dropped, `no-new-privileges`, no mounts or published ports, resource limits) and
  accepts nothing else from callers. It listens only on the private worker network. Never give
  another service the socket, and never add an agent operation that takes raw container options.
- Deployed apps run on one Docker network per organization, reachable only through Caddy.
- OpenTofu (Phase 4b) runs only Nimbora's own modules, installs providers only from the worker
  image's mirror against the committed lock file, and gets only the job's STS session. Saved
  plans are applied exactly, after approval by someone other than the requester.
- Apps on ECS (Phase 4c) run with no task role, pinned image digests, all Linux capabilities
  dropped, and a security group that admits only the load balancer.
- Cloud access (Phase 4) uses only roles assumed with a Nimbora-generated external ID and
  15-minute sessions. Customer credentials are never stored. Only the worker holds Nimbora's own
  AWS credentials, and the API cannot import AWS SDK code.
- Planned hardening (Phase 7): restricted build egress, per-organization builders or cache
  isolation, mTLS to BuildKit, microVM isolation, SBOMs and image signing.
- OpenTofu runs (Phase 4) follow the same model and receive only the short-lived credentials
  for one job.

## 9. AI safety (Phase 6)

Implemented in 6a (explanations): the model has no tools and cannot act; organizations opt in;
secrets are removed before anything is sent; untrusted material is delimited; answers are plain
text, labelled as AI-generated. See T-09, T-10, T-67.


- Agents use an allowlisted tool registry; each tool has a Pydantic input schema, a required
  permission, and a side-effect class (`read` | `propose`). There is no `execute` class.
- Tool calls are authorized as the invoking user and audited with `actor_type = agent`.
- Model output is untrusted input: validated, never `eval`ed, never interpolated into commands.

## 10. Supply chain

- Built images (Phase 5e): scanned with Trivy after every build and daily while live; results
  per build; environments may refuse releases with critical findings.
- Nimbora's OpenTofu modules: `trivy config` in CI, high and critical findings fail the build
  unless accepted with a written reason in `.trivyignore.yaml`.

- Lockfiles committed (`uv.lock`, `pnpm-lock.yaml`). CI runs `pip-audit` and `pnpm audit`.
- Container images: pinned base images, multi-stage builds, run as non-root, no build tools in
  the final image.
- Dependabot (or Renovate) for dependency updates.

## 11. Reporting vulnerabilities

See `SECURITY.md`.
