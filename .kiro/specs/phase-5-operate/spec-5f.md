# Phase 5f: Cost and budgets (and vulnerability alerts)

## Decisions (change via spec update)

| Question | Decision |
|---|---|
| Source | AWS Cost Explorer (`GetCostAndUsage`), daily unblended cost for the current and previous month, grouped by the cost allocation tag `nimbora-stack` that OpenTofu puts on every resource Nimbora creates. Costs without the tag are shown as "not attributed". |
| Attribution | A stack's cost belongs to its environment (service, database, site stacks). Network stacks (VPC, load balancer, ECS cluster) are shared by the environments in that network and shown per connection, not split. ECS services now propagate their tags to tasks (`propagate_tags = SERVICE`), so Fargate usage is attributed after the service is planned again. |
| Tag activation | AWS only reports costs by a tag after the tag is activated in the billing console (by the payer account), and only from then on; data appears up to 24 hours later. Nimbora checks the tag's status (`ListCostAllocationTags`) and says what to do. |
| Freshness and price | Cost Explorer charges $0.01 per request. The worker reads each connection once a day (schedule `nimbora-cost-refresh`, `COST_REFRESH_INTERVAL_HOURS`, 0 turns it off) and on request, at most once an hour per connection. Results are stored per day and stack. Current-month amounts are AWS estimates. |
| Budgets | An alert rule with the new metric `cost`: month-to-date cost of the environment in the account's currency. Fires once when over, resolves when the month starts over. Users add several rules for several thresholds (e.g. 80 % and 100 % of a budget). AWS environments only. |
| Vulnerability alerts | An alert rule with the new metric `vulnerabilities`: critical findings in the live release's latest image scan (Phase 5e). Fires when a scan (including the daily rescan) finds more than the threshold. All targets. |
| Permissions | Viewing costs: `cloud:read` (organization) and `environment:read` (per environment). Refreshing: `cloud:write`. |
| Role template | `5f-1`: `ce:GetCostAndUsage`, `ce:ListCostAllocationTags` (read only; Cost Explorer has no resource-level permissions). |
| Not verified | moto's Cost Explorer returns results the tests queue; Nimbora's requests, parsing, storage, attribution, and budget alerts are tested against them. Real billing data and tag activation are not. |

## Tasks
- [x] 1. Module `nimbora.modules.costs`: model (migration 0015, RLS), Cost Explorer reader, refresh workflow and schedule, API.
- [x] 2. Alert metrics `cost` and `vulnerabilities`.
- [x] 3. Template `5f-1`; ECS tag propagation.
- [x] 4. Web: costs per environment and per organization.
- [x] 5. Tests and docs.
