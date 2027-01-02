# Phase 6d: Organizations' own AI endpoints; build and plan read tools

## Decisions (change via spec update)

| Question | Decision |
|---|---|
| Own endpoint | An organization may send its AI requests (explanations and the assistant) to its own OpenAI-compatible endpoint instead of the instance's provider: base URL, model, optional API key. Off unless the operator sets `AI_ORG_ENDPOINTS_ENABLED`. |
| Who | Setting or removing it needs `org:write` and a signed-in person (not an API token), like connecting cloud accounts: it decides where organization data goes. Members (`org:read`) can see the host and model. Audited (`ai.endpoint.set`, `ai.endpoint.delete`) with the host and model, never the URL path or key. |
| Storage | `org_ai_endpoints` (migration 0019, RLS): the URL and key sealed with the organization's data key (as webhook URLs in 5d), host and model in clear for display. The key is write-only: omitted keeps it, empty removes it. Only the worker decrypts. |
| Network | The worker calls an admin-chosen URL, so like webhooks: HTTPS only, no credentials, query, or fragment in the URL; every address the name resolves to must be public; the connection goes to the checked address (Host and SNI set to the name), with no redirects and no proxy settings from the environment. `AI_ORG_ENDPOINTS_ALLOW_PRIVATE_NETWORKS` allows private addresses and plain http for models on the operator's own network. |
| No silent fallback | Once an organization has its own endpoint, it is the only destination. If the operator later turns the feature off, AI requests fail with a message instead of going to the instance's provider. |
| Redaction | The endpoint's API key is added to the values removed before sending. |
| New read tools | `list_builds` (the project's last 10 builds) and `read_build_log` (the end of a build's log, the newest failed build by default), both `project:read`; `list_plans` (the environment's recent OpenTofu plans), `infra:read`. |
| Not verified | Endpoints were tested against local fake servers over plain http with private networks allowed; the HTTPS path with SNI and certificate checks against a pinned address reuses the approach of 5d webhooks but was not exercised against a real TLS endpoint here. |

## Tasks
- [x] 1. Settings, `org_ai_endpoints` (migration 0019).
- [x] 2. API: get, set, remove; the effective provider in status, explanations, and the assistant.
- [x] 3. Worker: decrypt, check, pin; provider configs for explanations and the assistant.
- [x] 4. Read tools for builds, build logs, and plans.
- [x] 5. Web: endpoint card in organization settings; the assistant shows where requests go.
- [x] 6. Tests and docs.
