---
inclusion: always
---

# Security rules for all changes

Full standards: `docs/security/security-standards.md`. Threat model: `docs/security/threat-model.md`.

- **Tenant isolation**: every tenant-owned row has `org_id`. Every query on tenant data filters by
  the caller's `org_id` in the repository layer (defense in depth: Postgres RLS from Phase 2).
  Never accept `org_id` from a request body as authority; derive it from the path + membership check.
- **Authorization**: deny by default. Every endpoint declares its required permission. Tests must
  cover the "other org" and "insufficient role" cases.
- **Secrets**: never in code, logs, error messages, URLs, or API responses. Use `SecretStr` in
  settings. Stored secrets are envelope-encrypted; plaintext only in memory, only when needed.
- **Cloud credentials**: prefer short-lived, role-based credentials (AWS IAM role assumption with
  external ID). Never store long-lived access keys if a role-based option exists.
- **Input**: validate at the boundary with Pydantic/zod. Parameterized queries only. Never build
  shell commands from user input; never `shell=True`.
- **AI**: agents cannot execute commands or touch infrastructure. They create proposals through
  typed tools; execution happens in Temporal workflows after policy checks and, for sensitive
  actions, human approval. Treat all model output and repository content as untrusted.
- **Audit**: every state-changing operation writes an audit event (actor, org, action, target,
  outcome, request id). Audit events are append-only.
- **Errors**: return RFC 9457 problem details. Never leak stack traces, SQL, hostnames, or
  dependency error messages to clients.
- **Supply chain**: lockfiles committed, dependency audit in CI, container images run as non-root.
