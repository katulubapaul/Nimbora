# Phase 5d: Alerts and notifications

## Decisions (change via spec update)

| Question | Decision |
|---|---|
| Rules | Per environment: a metric, a threshold, and a duration (1–60 minutes), sent to chosen channels. Metrics: `down` (local: the container is not running; ECS: no healthy targets), `cpu` and `memory` (percent; local and ECS), `errors_5xx` (ECS: 5xx responses counted over the duration; static sites: 5xx error rate in percent), `latency` (ECS: average response time in seconds). A rule is refused when its environment's target cannot measure the metric. Up to 20 rules per environment. |
| Evaluation | A Temporal schedule (`nimbora-alert-checks`, every minute by default, `ALERT_CHECK_INTERVAL_MINUTES`, 0 turns it off) checks every enabled rule. On AWS one CloudWatch datapoint aggregated over the duration is compared; locally (one Docker sample per check) a rule fires once the value has been over the threshold for the whole duration. No data keeps the current state (it never fires or resolves on missing data), except `errors_5xx` on ECS, where no data means zero. |
| States | `ok` → `firing` → `ok` (resolved). Each transition is an alert event, kept 90 days, and is notified. A rule's state survives restarts (stored on the rule). |
| Channels | Per organization. **Email**: recipients are chosen from the organization's members (never arbitrary addresses, so Nimbora cannot be used to mail strangers); sent through the operator's SMTP server (`SMTP_*` settings, STARTTLS or TLS required in production). **Webhook**: HTTPS URL that receives a JSON body with a Slack-compatible `text`; signed with HMAC-SHA256 (`X-Nimbora-Signature`) using a per-channel secret shown once. |
| Secrets | Webhook URLs (Slack URLs are credentials) and signing secrets are envelope-encrypted like 5a secrets and never returned; the API shows only the host. Needs `NIMBORA_SECRETS_KEY`. |
| Egress | Only the worker sends. Webhooks: HTTPS only, the host is resolved and every address must be public (no loopback, private, link-local, multicast, or reserved ranges); the connection goes to the checked address (pinned, with SNI and certificate checks for the name), no redirects, 5-second timeout, 64 KiB response read at most. `WEBHOOK_ALLOW_PRIVATE_NETWORKS` (off) allows private targets and plain HTTP for self-hosted receivers and tests. |
| Delivery | At most once per channel and event (results recorded per channel; retries skip channels that succeeded). Failures are shown on the channel and the event. A test button sends a sample notification. |
| Permissions | Viewing rules, states, and events: `environment:read`. Viewing channels: `org:read`. Creating, changing, and deleting rules and channels, and test sends: new `alerts:write` (admins and owners, token-scopable). |
| Not verified | CloudWatch values come from moto with datapoints the tests write; email goes to a local SMTP server; webhooks to a local HTTPS server. |

## Tasks
- [x] 1. Module `nimbora.modules.alerts`: models (migration 0013, RLS), rules, channels, events, API.
- [x] 2. Evaluation workflow and schedule; CloudWatch aggregated reads; local samples through the agent.
- [x] 3. Delivery: SMTP and webhooks with the egress rules.
- [x] 4. Web: Alerts on the environment page; channels page.
- [x] 5. Tests and docs.
