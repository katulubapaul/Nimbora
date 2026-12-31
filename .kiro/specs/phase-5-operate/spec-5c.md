# Phase 5c: Logs and metrics

## Decisions (change via spec update)

| Question | Decision |
|---|---|
| Scope | Read app logs and basic metrics on each environment's page. No storage in Nimbora, no alerts yet (5d), no Prometheus/Loki/Grafana yet (later). |
| Local logs | The deploy agent reads the live container's output from Docker (json-file driver, 30 MB kept per container). Previous releases' containers are removed on deploy, so only the current release's output is available. |
| AWS logs | CloudWatch Logs, the ECS service's log group (30-day retention, created in 4c). Read newest first by walking back from now in growing windows. Static sites have no server logs. |
| Local metrics | One sample from Docker per request (CPU share of the host, memory without page cache, processes). No history. |
| AWS metrics | CloudWatch: ECS CPU and memory; load balancer requests, 5xx, and response time for the environment's target group; CloudFront requests and error rates for sites. One period per chart (about 60 points). |
| Who reads | Only the worker, which can reach the agent and AWS. The API starts a short workflow and waits up to 30 seconds. The worker writes the result to the shared artifact store (never into Temporal's history), and the API deletes it after reading. |
| Permissions | Metrics: `environment:read`. Logs: new `logs:read` (developers and up, token-scopable), because app output may contain anything the app prints. |
| Limits | Up to 2000 lines and 256 KiB per read; search is a literal, case-insensitive substring locally and a quoted CloudWatch term on AWS (no double quotes); 30 reads per user and organization per minute. |
| Role template | `5c-1`: `cloudwatch:GetMetricData` and `ListMetrics` (read only; no resource-level permissions exist for them). Logs already fall under the apps policy (`/nimbora/*` log groups). |
| Not verified | CloudWatch reads run against moto with events and datapoints the test writes. |

## Tasks
- [x] 1. Agent: logs and stats operations limited to the caller's own containers.
- [x] 2. Worker: `ReadObservations` workflow; CloudWatch Logs and metrics readers.
- [x] 3. API: `GET …/logs` and `GET …/metrics`, rate limits, `logs:read`.
- [x] 4. Template `5c-1`.
- [x] 5. Web: Logs and metrics page per environment.
- [x] 6. Tests and docs.
