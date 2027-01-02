# Phase 6c: More proposal kinds, app sizes, and auto-approval

## Decisions (change via spec update)

| Question | Decision |
|---|---|
| New proposals | `propose_alert_rule` (`alerts:write`): a rule on a metric the environment can measure, optionally sent to the organization's enabled channels. `propose_app_size` (`infra:write`): the app's size and task count on ECS. |
| App sizes | New environment settings `app_size` (`small` 0.25 vCPU/512 MiB, `medium` 0.5/1024, `large` 1/2048, `xlarge` 2/4096, all valid Fargate pairs) and `app_tasks` (1–4). ECS deployments use them for the task definition and the service's desired count; they apply from the next deployment, like variables. Local Docker ignores them. Changing them needs `infra:write` because they change the AWS bill. |
| Auto-approval (ADR-0003) | Off by default. An admin (`org:write`) may let these low-risk kinds apply without a person: `create_alert_rule`, `set_variable`, `delete_variable`, `rollback`. Never `database_size` or `app_size` (cost), never in protected environments, and only if the person who asked may make the change (their permissions when asking, narrowed to their current role). The change runs through the normal service code as the assistant acting for the asker (audit actor `agent`, on behalf of the asker), after `ai.proposal.auto_approve`. If it fails its checks, the proposal stays open for a person and the failure is audited. The model is told the outcome. |
| Display | Auto-approved proposals are labelled as such; the assistant page and settings say when some kinds apply automatically. |
| Not verified | Sizes and desired counts were checked in moto's ECS (task definition CPU/memory, service desired count). Real Fargate scheduling of several tasks behind the load balancer is not verified. |

## Tasks
- [x] 1. `core.app_sizes`; `environments.app_size`, `app_tasks`; `organizations.ai_auto_approve`; `ai_proposals.auto_approved`; kinds check widened (migration 0018).
- [x] 2. ECS deployments use the size and task count.
- [x] 3. Propose tools for alert rules and app sizes; shared `assistant.apply`; auto-approval.
- [x] 4. Web: app size on AWS environments, the policy in organization settings, labels.
- [x] 5. Tests and docs. Also: the public roadmap page shows phases 4 and 5 as available.
