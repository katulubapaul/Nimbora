# Phase 4b: Infrastructure plans, approvals, and the network

## Decisions taken for this increment (change via spec update)

| Question | Decision |
|---|---|
| State | An S3 bucket in the customer account, created by the updated CloudFormation template (`4b-1`): versioned, encrypted, public access blocked, TLS only, retained when the stack is deleted. Locking uses OpenTofu's S3 lock file (`use_lockfile`), so no DynamoDB table. |
| Network | One network stack per connection and region: a VPC with 2 public and 2 private subnets in 2 availability zones, an internet gateway, and route tables. **No NAT gateway** (about $33 per month each). Services in 4c run in public subnets behind security groups; databases in 4d use private subnets, which need no internet access. |
| What OpenTofu runs | Only modules shipped with Nimbora. User input reaches them only as validated values in a JSON variables file. No `local-exec`, no external data sources, no user HCL. |
| Approval | Every plan with changes needs approval (`infra:approve`, admins and owners, never API tokens) from someone other than the requester. **Exception:** when no other member can approve (one-admin organizations), the requester may approve after typing the stack name. The audit log records `self_approved`. |
| What gets applied | Exactly the approved plan file (stored with its SHA-256 and checked before apply). If the infrastructure changed after planning, OpenTofu refuses the stale plan and the user plans again. |
| Destroy | A destroy plan needs the stack name typed when requested, and the same approval. |
| Plan lifetime | 24 hours, then it expires. One open plan per stack at a time. |
| Cost estimates | Not in 4b. |
| Proposals | Plans carry their own approval for now. A generic proposals table comes with AI agents (Phase 6). |

## Requirements

### R1: Connection readiness
1. Verification also checks that the session can read the state bucket. A verified connection
   whose role predates `4b-1` shows "Update the stack" and cannot run infrastructure plans.

### R2: Plans
1. A member with `infra:write` (admins and owners) requests a network plan for a connection
   and region with a CIDR block (`/16` to `/20`, private ranges only; default `10.40.0.0/16`).
2. The worker assumes the role (1-hour session), runs `tofu init` and `tofu plan -out`, and
   records the summary: resources to add, change, and destroy, with each resource's address
   and actions, and the plan output (capped).
3. Plans without changes finish as `no_changes`. Plans with changes wait in
   `awaiting_approval`.

### R3: Approve and apply
1. An approver (see decisions) approves or rejects. The requester can discard their own plan.
2. Approval starts the apply: the worker checks the plan file's hash, runs `tofu apply` on it,
   reads the outputs (VPC and subnet IDs), and marks the stack `ready`.
3. Failures keep the OpenTofu output and a plain-language error.

### R4: Runner safety
1. OpenTofu runs as a subprocess with a minimal environment: the session credentials, a CLI
   config that installs providers only from the local mirror (no network downloads), and the
   committed lock file with provider hashes.
2. Each run has a private working directory, a time limit, and an output cap; the process
   group is killed on cancellation or timeout.

### R5: Web
The connection page shows each region's network (status, CIDR, VPC and subnet IDs) and a "Plan
network" form. A plan page shows the summary, the resource list, the output, and the actions
(approve, reject, discard), and refreshes while work is running.

## Design summary
- **Module** `nimbora.modules.infra` (below `deployments`, above `providers`): `models`
  (`InfraStack`, `InfraPlan`), `service`, `router`, `workflows`, `activities`, `tofu.py`
  (runner), and `modules/aws_network/` (the OpenTofu module and its lock file).
- **Provider seam:** `providers.service.connection_for_infra()` returns a plain dataclass (role
  ARN, external ID, account, state bucket), so `infra` never touches the connection model.
- **Migration 0007:** `infra_stacks`, `infra_plans` (RLS); `cloud_connections.template_version`.
- **Verification:** integration tests run the real OpenTofu binary and the real AWS provider
  against moto (an open-source AWS emulator) for STS, S3, and EC2. CI installs OpenTofu and the
  provider mirror with checksums. Not verified against real AWS.

## Tasks

- [x] 1. Role template `4b-1`: state bucket (versioned, encrypted, public access blocked, TLS
  only, retained) and inline policies for that bucket and for network resources tagged
  `managed-by=nimbora`. Verification records the template version (state bucket reachable).
- [x] 2. OpenTofu module `aws_network` (pinned provider 6.75.0, committed lock file).
- [x] 3. Runner (`tofu.py`): workspace generation, mirror-only CLI config, minimal environment,
  capped and redacted output, timeouts, process-group kill.
- [x] 4. `nimbora.modules.infra`: models, migration 0007 (RLS, one open plan per stack as a
  partial unique index), service, router, `PlanInfrastructure` / `ApplyInfrastructure`
  workflows, activities; connection deletion refused while stacks hold resources (event).
- [x] 5. Permissions `infra:read` (all), `infra:write` (admin, owner; token-scopable),
  `infra:approve` (admin, owner; never tokens).
- [x] 6. Tests: `tests/integration/test_infra.py` (11 tests, real OpenTofu and AWS provider
  against moto), `tests/unit/test_tofu_runner.py` (5 tests, including that `tofu init` with an
  empty mirror fails even with network access), template checks with cfn-lint.
- [x] 7. Web: Networks section on the connection page, plan page (summary, resources, output,
  approve / reject / discard, self-approval confirmation), destroy with typed confirmation.
- [x] 8. Worker image target with OpenTofu and the provider mirror; Compose volume; CI installs
  OpenTofu for tests and runs plan → approve → apply → destroy in the Compose smoke test against
  moto.
- [x] 9. Docs.

## Verification notes

- Real OpenTofu 1.13.14 and the real AWS provider 6.75.0 run against moto 5.2.7 locally and in
  CI. This checks the module, state handling (S3 backend with lock file), plan files, and the
  pipeline. It does not check AWS's IAM evaluation of the role policies.
- Browser walkthrough: 13/13 (plan, review, self-approval by the only admin, apply, network
  shown, destroy requested by one admin and approved by another).
- Bugs found while testing: plan IDs used random UUIDs, breaking newest-first order (now
  time-ordered); a failed integrity check before apply would have marked the stack failed (now
  only after OpenTofu starts applying); a duplicate accessible name on the plan page.
- Not verified against real AWS. `docs/integrations/aws.md` lists the checks.
