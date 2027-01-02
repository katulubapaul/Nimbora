# Threat model

Status: draft v0.1. Method: STRIDE per component and trust boundary. Revisit at the start of
every phase; each phase spec lists the threats it addresses.

## Assets

| Asset | Why it matters |
|---|---|
| Cloud access (assumed-role credentials) | Full control of the user's infrastructure and data |
| Application secrets (env secrets, DB passwords) | Compromise of user workloads |
| Source code access (GitHub App tokens) | IP theft, supply-chain injection |
| Nimbora KEK / data keys | Decrypts all stored secrets |
| Session cookies and API tokens | Account takeover |
| Audit log | Forensics and accountability; tampering hides attacks |
| Build artifacts and images | Supply-chain integrity |
| Tenant metadata | Confidentiality between organizations |

## Trust boundaries

1. Internet ↔ Web/API (untrusted clients, webhooks).
2. API ↔ backing services (Postgres, Redis, Temporal).
3. Control plane ↔ runners (runners execute untrusted user code and builds).
4. Control plane ↔ user cloud accounts (STS-assumed roles).
5. Control plane ↔ AI model providers (prompts may contain sensitive context; responses untrusted).
6. Organization ↔ organization (tenant isolation inside one Nimbora instance).
7. Worker ↔ deploy agent ↔ Docker host (Phase 3c): the agent holds the Docker socket; deployed
   apps run untrusted user code on the same host as Nimbora.

## Threats and mitigations

| ID | STRIDE | Threat | Mitigation | Phase |
|---|---|---|---|---|
| T-01 | Spoofing | Credential stuffing / brute force on login | Argon2id, rate limits per IP and per account (fail closed), uniform failures; MFA (TOTP/WebAuthn) later | 2 ✓ (MFA later) |
| T-02 | Spoofing | Forged GitHub webhooks | HMAC-SHA256 signature verification with constant-time compare; delivery-ID replay protection | 3a ✓ |
| T-03 | Tampering | CSRF on cookie-authenticated mutations | API accepts bearer tokens only (no cookies); web mutations are server actions (POST + Origin check) with SameSite=Lax cookies (ADR-0005) | 2 ✓ |
| T-04 | Info disclosure | Cross-tenant data access (IDOR) | Org-scoped queries, path-based tenancy with membership check, Postgres RLS, 404 for non-members, composite FKs, tests | 2 ✓ |
| T-05 | Elevation | Role escalation (developer grants self admin) | Permission checks on membership changes; only owners manage owners; invitations capped at inviter's role; token scopes capped at creator's role; last-owner invariant | 2 ✓ |
| T-06 | Info disclosure | Secrets in logs, errors, or IaC state | Redacting log processor, `SecretStr`, generic error bodies, secrets passed via cloud secret store refs not plaintext | 1 (logs/errors), 5 |
| T-07 | Elevation | Malicious repo code escapes build and reaches control plane | Rootless BuildKit in its own container on a `builder` network without access to Postgres, Valkey, Temporal, or the API; no host Docker socket; CPU, memory, PID, and time limits; registry credentials only in a 0600 file on the worker. Residual: build steps have internet egress; the cache is shared across orgs; no mTLS between worker and BuildKit | 3b ✓ (residuals tracked for Phase 7) |
| T-08 | Elevation | Over-privileged cloud role | Least privilege per increment: the 4a role grants no permissions; later increments add versioned policies. 15-minute STS sessions, never stored | 4a ✓ (policies grow in 4b–4d) |
| T-34 | Spoofing | Confused deputy: a tenant points Nimbora at another tenant's role | Nimbora generates a unique external ID per connection, never user-chosen; the trust policy requires it; verification fails if the role can be assumed without it | 4a ✓ |
| T-36 | Elevation | OpenTofu as a code-execution path (malicious modules, providers, or inputs) | Only Nimbora's own modules run; inputs are validated values in a JSON variables file; no local-exec or external data sources; providers only from the image's mirror, matched to the committed lock file (`-lockfile=readonly`); the process gets only the job's STS session (no worker secrets, no instance metadata) | 4b ✓ |
| T-37 | Tampering | Applying something other than what was approved | The saved plan file is applied, after checking its SHA-256; OpenTofu refuses stale plans; plans expire after 24 hours; approval by someone other than the requester (a sole admin must type the stack name; recorded as `self_approved`) | 4b ✓ |
| T-38 | Elevation | Customer role used beyond Nimbora's resources | Policies allow changing and deleting only EC2 network resources tagged `managed-by=nimbora`, creating them only with that tag, and the state bucket's objects. Residual: `ec2:Describe*` is account-wide (read-only), and tag-based IAM conditions are not yet verified on real AWS | 4b ✓ (verify on AWS) |
| T-39 | Elevation | A deployed app on ECS reaches AWS or other apps | Tasks get no task role (no AWS permissions); the execution role only pulls `nimbora/*` images and writes `/nimbora/*` logs; the task security group accepts traffic only from the load balancer; capabilities dropped; root images refused. Residual: tasks have public IPs and outbound internet (no NAT); apps in one network share the load balancer | 4c ✓ (verify on AWS) |
| T-40 | Info disclosure | App traffic in clear text | Custom domains on AWS are HTTPS only (TLS 1.2+ on the load balancer and CloudFront; port 80 redirects). The load balancer's own address stays plain HTTP and the UI says so; local apps are HTTP until local domains arrive | 5b ✓ (AWS; moto), later (local) |
| T-41 | Tampering | A different image than the release runs on ECS | The worker copies manifests and blobs checking every digest, ECR tags are immutable, and the task definition pins `repository@sha256:…` | 4c ✓ |
| T-42 | Info disclosure | Database passwords exposed through Nimbora | AWS generates the password and keeps it in Secrets Manager under a per-connection KMS key; Nimbora's role cannot read secret values; ECS injects it at task start, so it is not in the task definition, OpenTofu state, logs, or Nimbora's database | 4d ✓ (verify on AWS) |
| T-43 | Elevation | Database reachable from outside the app | Private subnets, not publicly accessible, security group admits 5432 only from the environment's task security group (test fails if a CIDR rule appears), TLS required by `PGSSLMODE=require` | 4d ✓ |
| T-44 | Info disclosure | Static site bucket readable directly or over HTTP | Public access blocked; bucket policy admits only the site's own CloudFront distribution (`AWS:SourceArn`) and denies non-TLS requests; only files under the image's web root are uploaded (never nginx config) | 4e ✓ (TLS statement checked statically; moto ignores conditions) |
| T-45 | Tampering | Changes made in the AWS console go unnoticed | Daily refresh-only comparison of every stack, reported with resources and attributes and audited (`infra.drift_detected`); restoring needs a normal approved plan | 4e ✓ |
| T-46 | Info disclosure | App secrets read through Nimbora | Write-only API (values never returned, not even to their author), names only in audit events, input never echoed in validation errors, envelope encryption at rest with per-org data keys and associated data; only the worker can decrypt (import-linter) | 5a ✓ |
| T-47 | Tampering | Ciphertext moved to another variable, environment, or org to have it delivered elsewhere | AES-GCM associated data names org, environment, and variable; wrapped data keys are bound to their org; tests copy ciphertext between rows and expect failure | 5a ✓ |
| T-48 | Elevation | A variable overrides what Nimbora sets (`PORT`, database settings) or the platform (`AWS_*`, `ECS_*`) | Reserved names refused by the API, checked again by the deploy agent, `PG*` refused while a Nimbora database is attached and deployments fail if one was set earlier | 5a ✓ |
| T-49 | Info disclosure | App secrets on ECS exposed in the task definition or OpenTofu state | Secrets Manager secret per environment under the connection's KMS key, written by the worker through the API; task definitions hold only `valueFrom` references pinned to a version; destroying the app schedules the secret for deletion (7 days) | 5a ✓ (moto; verify on AWS) |
| T-50 | Spoofing | Someone attaches a domain they do not control and receives its traffic or a certificate | A name is attached only after ACM issued a certificate for it, which needs the validation record in that name's DNS; names are unique per organization; CloudFront refuses names used by another distribution | 5b ✓ (moto issues without DNS; verify on AWS) |
| T-51 | Info disclosure | Wrong app served for a host name, or a certificate for another name | Each environment gets one host rule (exact names, no wildcards) and its own certificate; unknown names get a 404 with a placeholder certificate | 5b ✓ |
| T-52 | Tampering | Certificates or listeners outside Nimbora changed or deleted by its role | ACM actions only on certificates tagged `managed-by=nimbora` (requests must carry the tag); listeners and rules only on load balancers named `nimbora-*`; the role can never export certificates | 5b ✓ (template) |
| T-53 | Info disclosure | Placeholder certificate's private key exposed | Generated by OpenTofu, kept only in the stack's state in the customer's encrypted state bucket; it protects only the 404 for unknown names | 5b ✓ |
| T-54 | Info disclosure | App logs (which may contain secrets the app prints) read by the wrong people | Separate `logs:read` permission (developers and up); the agent only returns logs of containers labelled with the caller's organization and environment; RLS on every lookup; Nimbora stores no log content: results pass through the artifact store and are deleted after reading, never through Temporal's history | 5c ✓ |
| T-55 | DoS | Log and metric reads used to load Docker, AWS, or Nimbora | 30 reads per user per minute; at most 2000 lines and 256 KiB per read; 30-second timeout; CloudWatch pagination capped | 5c ✓ |
| T-56 | Injection | Search text changes the CloudWatch filter | Searches are a single quoted term; double quotes and control characters are refused | 5c ✓ |
| T-57 | Elevation / Info disclosure | SSRF: a webhook URL makes the worker call internal services or cloud metadata | Worker only; HTTPS only; every resolved address must be public (loopback, private, link-local incl. 169.254.169.254, CGNAT, multicast, reserved, IPv4-mapped refused); the connection is pinned to the checked address (SNI and certificate checked for the name), so DNS rebinding cannot change it; no redirects; 5 s timeout; response read capped at 64 KiB; errors never include the URL | 5d ✓ |
| T-58 | Info disclosure | Webhook URLs (often credentials, e.g. Slack) or signing secrets leaked | Envelope-encrypted at rest with the 5a keys and associated data; never returned by the API (host only); not in audit metadata; validation errors never echo input; the web form never refills the URL | 5d ✓ |
| T-59 | Spoofing | Someone forges alert webhooks to a receiver | Each channel has its own signing secret (shown once); `X-Nimbora-Signature` is HMAC-SHA256 over timestamp and body | 5d ✓ |
| T-60 | Abuse | Nimbora used to send email to strangers | Email recipients must be current members of the organization; members who leave stop receiving mail; subject lines cannot inject headers | 5d ✓ |
| T-61 | DoS | Alert evaluation or notifications overload Nimbora or receivers | At most 20 rules per environment and 50 channels per organization; one schedule run at a time; each event is notified once per transition, at most once per channel | 5d ✓ |
| T-62 | Tampering / Elevation | A release with known critical vulnerabilities reaches production | Every successful build is scanned with Trivy and live releases are rescanned daily; environments can block releases whose latest scan has critical findings, checked again at approval; while scanning is off or unfinished, blocking environments refuse too | 5e ✓ |
| T-63 | Info disclosure | Registry credentials leak through the scanner | Trivy runs on the worker only and gets credentials through its environment, never its arguments; its error output is shortened before it is stored | 5e ✓ |
| T-64 | Tampering | Insecure defaults in Nimbora's own infrastructure code | CI runs `trivy config` on the OpenTofu modules and fails on high and critical findings; accepted ones are listed with reasons in `.trivyignore.yaml` | 5e ✓ |
| T-65 | Info disclosure | An organization's AWS spending seen by people who should not | Costs are stored per organization under RLS; the organization view needs `cloud:read`, an environment's cost `environment:read`; refreshing needs `cloud:write` | 5f ✓ |
| T-66 | Elevation / DoS | Cost reads used to change billing settings or run up Cost Explorer charges | The role may only call `ce:GetCostAndUsage` and `ce:ListCostAllocationTags` (read only); reads are daily, and on request at most once an hour per connection | 5f ✓ |
| T-35 | Info disclosure | Nimbora's own AWS credentials exposed through the API | Only the worker holds them; the API's routers and services cannot import boto3 or the STS code (import-linter contract); Compose passes credentials to the worker only | 4a ✓ |
| T-09 | Tampering | Prompt injection via repo content/logs causes agent to take harmful action | 6a: the model has no tools at all and its answer is stored and shown as plain text (no HTML, no links); logs go in a block delimited by a random marker and the instructions say to treat it as data; answers are labelled AI-generated. 6b: registered tools only, each `read` or `propose`; tools are bound to one environment and run with the asker's permissions (as granted when they asked, narrowed to their current role; removed members' turns stop); propose tools only store a validated proposal, which a signed-in person with the change's own permission approves, and the change then runs through the normal service (protected deployments and infrastructure plans still need their own approval); proposals are shown from the stored payload, with the AI's reason marked untrusted; each tool result is redacted and wrapped in random markers; `ai.propose` is audited as actor `agent` on behalf of the asker. 6c: an organization may let only `create_alert_rule`, `set_variable`, `delete_variable`, and `rollback` apply without a person (off by default, `org:write`, audited); never database or app size changes, never in protected environments, only if the asker may make the change; the change is audited as the agent on the asker's behalf | 6a ✓, 6b ✓, 6c ✓ |
| T-10 | Info disclosure | Sensitive data sent to model provider | Off per instance (`AI_PROVIDER=none`) and per organization (opt-in by an admin, audited); only failure messages, build settings, and 12 KiB of build log are sent, never variables; on the worker, the environment's secret values and Nimbora's own secrets are removed, then common secret formats (best effort); the prompt is not stored; provider choice includes self-hosted models. 6d: organizations may use their own OpenAI-compatible endpoint (operator opt-in; set by a signed-in admin, audited); its URL and key are sealed, the key is write-only and redacted from prompts, and once set there is no silent fallback to the instance's provider. 6b: tool results (status, releases, plain variables, logs, metrics, alerts, scans, costs, database size) are sent only for tools the asker may use; secret values are never read; results and prompts are not stored, questions and answers are (RLS, deletable), and reading them needs `logs:read` | 6a ✓, 6b ✓ |
| T-68 | Elevation (SSRF) | An admin points the organization's AI endpoint at an internal service to make the worker call it | Off unless the operator enables organization endpoints; HTTPS only, no credentials, query, or fragment in the URL; every resolved address must be public (unless the operator allows private networks), and the call goes to the checked address with no redirects or environment proxies; responses are parsed as model output only and never shown raw | 6d ✓ |
| T-67 | DoS / cost | AI requests used to run up the provider bill | `deployment:write` to ask; per-organization hourly limit; one request per failure at a time; bounded prompts and answers; no automatic retries. 6b: `AI_ASSISTANT_TURNS_PER_HOUR` per organization, one running question per conversation, at most 6 model calls and 8 tool calls per question, 6 KiB per tool result, 64 KiB per prompt; at most 3 proposals per question and 20 open per environment, expiring after 24 hours | 6a ✓, 6b ✓ |
| T-11 | Repudiation | Actor denies performing an action | Append-only audit log with actor, request ID, IP; DB role without UPDATE/DELETE on audit table | 2 ✓ |
| T-12 | DoS | Resource exhaustion via large bodies or many builds | Request body size limit, auth rate limits, bounded password-hash concurrency, per-org quotas for builds/workflows | 1–2 ✓, 3 |
| T-13 | Tampering | Dependency or image supply-chain compromise | Lockfiles, dependency audit in CI, pinned base images, image digests in releases, vulnerability scans of every built image (5e), SBOM + signing (Phase 7) | 1, 3, 5e, 7 |
| T-14 | Info disclosure | Insecure production configuration (debug, wildcard CORS, default keys) | Startup validation refuses to boot insecure prod config | 1 |
| T-15 | Spoofing | Host header attacks / cache poisoning | Trusted host allowlist | 1 |
| T-16 | Info disclosure | Clickjacking, MIME sniffing, referrer leaks | Security headers on API and web (CSP, X-Frame-Options/frame-ancestors, nosniff, Referrer-Policy) | 1 |
| T-17 | Tampering | Request ID header injection into logs | Validate inbound `X-Request-ID` against a strict pattern, otherwise replace | 1 |
| T-18 | Elevation | SSRF via user-supplied URLs (webhooks, git URLs) | Alert webhooks: see T-57. Git sources come only through the GitHub App. An egress proxy for builds and apps is Phase 7 | 5d ✓ (webhooks), 7 |
| T-19 | Info disclosure | KEK compromise | Data keys per org; KEK only in API and worker environments, never in the database or logs. Residual: the KEK sits in process environment; KMS-held KEK and rotation are Phase 7 | 5a (partial), 7 |
| T-20 | Elevation | Stolen or over-scoped API token | Org-bound tokens, scopes ∩ creator's current role, no token/owner management scopes, expiry ≤ 365 days, revocation, revoked when the member leaves | 2 ✓ |
| T-21 | Tampering | Open redirect after sign-in (`?next=`) | Only same-site relative paths accepted | 2 ✓ |
| T-22 | Spoofing | Installation hijacking: forged `installation_id` in the GitHub callback links someone else's repositories | Single-use state bound to user and org; GitHub must confirm via the user's OAuth token that the user can access the installation; one org per installation | 3a ✓ |
| T-24 | Tampering | Dockerfile injection through spec values (commands, versions) | Generated Dockerfiles use fixed instructions; values only as JSON strings in exec form, validated tags, or integers; control characters rejected | 3b ✓ |
| T-25 | Info disclosure | Repository secrets (`.env`) baked into images | `.git`, `.env`, `.env.*` always added to `.dockerignore`; verified in CI by inspecting a built image | 3b ✓ |
| T-26 | Elevation | Compromised worker or API uses the Docker socket to take over the host | Only the deploy agent mounts the socket. It accepts a fixed set of operations, each building the container config itself: images only from the Nimbora registry prefix and pinned by digest, root images refused, all capabilities dropped, `no-new-privileges`, no binds, mounts, published ports, or privileged mode, CPU/memory/PID limits, names and labels derived from IDs. Token auth (constant-time compare); reachable only on a private network shared with the worker; the API is not on it. The agent imports only `nimbora.core` (import-linter). Residual: an attacker holding the token can still start Nimbora-built images and remove Nimbora-managed containers | 3c ✓ |
| T-27 | Elevation | Deployed app attacks Nimbora or the proxy | Apps run on a per-org Docker network with only Caddy and the agent attached; no route to Postgres, Valkey, Temporal, the API, the worker, BuildKit, or the registry. The agent listens only on its private network address and Caddy's admin API only on a separate network, so neither is reachable from app networks (checked in CI from inside a deployed container) | 3c ✓ |
| T-28 | Info disclosure | One org's app reaches another org's app | Separate Docker network per org. Residual: an app can request any hostname through Caddy's public port, exactly as an internet client could; apps have internet egress | 3c ✓ (egress controls Phase 7) |
| T-29 | Elevation | Self-approval or automation approving production deploys | `deployment:approve` is admin/owner only, cannot be granted to API tokens, and the requester cannot approve their own deployment; approvals and rejections are audited | 3c ✓ |
| T-30 | Tampering | Release swapped after approval | Releases are immutable rows pinned to an image digest; the agent pulls by digest; rollbacks redeploy an existing release | 3c ✓ |
| T-31 | Spoofing | Account takeover by linking a GitHub account to an existing user with the same email | Never linked automatically; linking needs a signed-in session and a link state issued to that same user. Identities match on GitHub's numeric ID, not login or email | 3d ✓ |
| T-32 | Spoofing | Login CSRF: victim is signed into the attacker's account through a crafted callback URL | `state` bound to the starting browser by an HttpOnly SameSite=Lax cookie and checked before the API is called; API state is single use, purpose-bound, and expires in 10 minutes; PKCE S256 with the verifier kept server-side; starting a flow is a POST | 3d ✓ |
| T-33 | Info disclosure | GitHub user tokens leaked or reused | Used once to read the user and emails, never stored or logged | 3d ✓ |
| T-23 | Elevation / DoS | Hostile archives (zip slip, symlinks, bombs) during analysis | Archives are never extracted or executed; only regular files with clean relative paths are visible; limits on entries, declared size, and per-file reads; upload ≤ 50 MiB, snapshot ≤ 100 MiB | 3a ✓ |

## Residual risks and assumptions

- The deploy agent is root-equivalent on its host through the Docker socket. Run Nimbora on a
  host dedicated to it and to the apps it deploys; do not share it with unrelated workloads.
- Deployed apps share the host kernel with Nimbora (containers, not VMs). A kernel or container
  runtime escape gives host access. Multi-tenant instances should wait for cloud targets
  (Phase 4) or stronger isolation.
- A self-hosting operator with host access can read everything; Nimbora does not defend against
  its own operator. Documented clearly.
- Losing `NIMBORA_SECRETS_KEY` makes every stored secret unreadable; operators must back it up
  separately from the database. Anyone holding both the key and a database copy can decrypt.
- Users who grant broader IAM permissions than the template accept the larger blast radius.
- The model provider sees whatever context is sent after redaction; redaction is best-effort for
  unknown secret formats.
