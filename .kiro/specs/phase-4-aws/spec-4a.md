# Phase 4a: AWS connections

## Requirements

### R1: Create a connection
1. Admins and owners (`cloud:write`) create an AWS connection with a name and a default region.
   Nimbora generates an external ID: random, unique per connection, never chosen by the user.
2. Nimbora shows how to create the role:
   - a CloudFormation template (download) and the `aws cloudformation deploy` command;
   - the same trust policy as JSON for people who create the role by hand.
   The trust policy allows only Nimbora's AWS principal (`NIMBORA_AWS_PRINCIPAL_ARN`) and only
   with the external ID. The role gets no permissions in 4a.
3. The admin pastes the role ARN. Only `arn:aws:iam::<12 digits>:role/<path/name>` is accepted.

### R2: Verify
1. Verification runs on the worker (Temporal workflow `VerifyCloudConnection`):
   1. assume the role with the external ID (15-minute session);
   2. call `GetCallerIdentity` with the session and check that the account matches the ARN;
   3. try to assume the role **without** the external ID. If that succeeds, the role is open to
      confused-deputy attacks: verification fails and says how to fix the trust policy.
2. The connection shows `pending`, `verifying`, `verified`, or `failed`, the time of the last
   check, and a plain-language error. Changing the role ARN resets it to `pending`.
3. No credentials are stored. Session credentials live only in the activity's memory.

### R3: Access
1. `cloud:read` (all members) lists connections and sees the external ID and setup instructions.
2. `cloud:write` (admin, owner) creates, updates, verifies, and deletes. It cannot be granted to
   API tokens: connecting cloud accounts is a human decision.
3. Every change and verification result is audited.
4. Connections are tenant data (RLS).

### R4: Web
An organization page "Cloud" lists connections with status, and a setup page per connection:
the steps, template download, command, trust policy, role ARN form, and "Verify".

## Design summary
- **Module** `nimbora.modules.providers` (below `deployments`, above `builds`):
  `models.CloudConnection`, `service`, `router`, `workflows`, `activities`, and
  `aws/` (`templates.py`: trust policy and CloudFormation template; `sts.py`: boto3 STS calls).
- **Settings:** `aws_principal_arn` (required to enable AWS), `aws_sts_region` (default
  `us-east-1`), `aws_endpoint_url` (unset in production; used by tests; renamed from `aws_sts_endpoint_url` in 4b).
- **Migration 0006:** `cloud_connections` with RLS; unique `external_id`; unique (`org_id`, `name`).
- **Verification:** the simulated STS (`tests/helpers/fake_aws.py`) speaks the real STS query
  protocol, checks SigV4 access keys, evaluates trust policies (principal and
  `sts:ExternalId` condition), and issues session credentials. The CloudFormation template is
  checked with `cfn-lint`.

## Tasks

- [x] 1. Settings, permissions (`cloud:read`, `cloud:write` not token-scopable), migration 0006.
- [x] 2. `nimbora.modules.providers`: templates, STS verification, service, router, workflow,
  activities; import contracts (no boto3 in the API side, no other modules' models).
- [x] 3. Simulated STS (`tests/helpers/fake_aws.py`). Checked by hand against boto3: valid
  SigV4 passes, a wrong secret or a missing session token fails, a missing or wrong external ID
  is denied.
- [x] 4. Tests: `tests/integration/test_cloud_connections.py` (17 tests: verify end to end with
  the template's own trust policy, a role without the external ID condition, roles Nimbora cannot
  assume, transient errors retried, AWS down for good, a result for a replaced role ARN discarded,
  missing worker credentials, permissions and tenant isolation,
  ARN and input validation, not configured); `tests/unit/test_aws_templates.py` (cfn-lint and
  policy checks, 9 tests).
- [x] 5. Web: Cloud tab, connection list and create form, setup page (template download,
  commands, trust policy, role ARN, verify, remove).
- [x] 6. Compose (`NIMBORA_AWS_PRINCIPAL_ARN`, `docker-compose.aws.yml` for worker-only
  credentials), docs (`docs/integrations/aws.md`, API contracts, data model, threat model
  T-08/T-34/T-35, security standards, configuration reference, roadmap).

## Verification notes

- Browser walkthrough against the simulated STS: 9/9 (create, commands, template download, a
  user ARN refused, an open role refused, the downloaded template's role verified, list,
  remove).
- Not verified against real AWS. `docs/integrations/aws.md` has the checklist.
