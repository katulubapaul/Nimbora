# Phase 4: AWS

Covers FR-301 to FR-305 (`docs/product/requirements.md`). Split into increments, each with its
own spec, tests, and docs.

| Increment | Scope | Status |
|---|---|---|
| **4a** | AWS connections: IAM role with external ID, CloudFormation template, verification through STS (including a check that the external ID is enforced) | Implemented (`spec-4a.md`) |
| 4b | OpenTofu runner, plan → approval → apply pipeline, state in the user's account, networking (VPC) | Implemented (`spec-4b.md`) |
| 4c | ECS on Fargate as a deployment target (image copy to ECR, ALB, health-checked rollout, rollback) | Implemented (`spec-4c.md`) |
| 4d | RDS PostgreSQL for apps on ECS (AWS-managed password, injected by ECS) | Implemented (`spec-4d.md`) |
| 4e | S3 + CloudFront for static sites, drift detection (Redis deferred: no way to test it) | Implemented (`spec-4e.md`) |

## Decisions for the whole phase (change via spec update)

| Question | Decision |
|---|---|
| Real AWS for tests | None available. AWS calls are tested against a simulated AWS that enforces the rules Nimbora relies on (trust policies, external IDs, SigV4 credentials). Everything is marked **not verified against AWS** until someone runs the manual checklist. |
| First compute target | ECS on Fargate behind an ALB (4c). App Runner later. |
| Approvals | Every infrastructure change that creates or destroys resources needs approval from someone other than the requester, on every environment. Updates that only change a service's image follow the environment's protection setting, like 3c deployments. |
| Who holds AWS credentials | Only the worker. The API never calls AWS. Nimbora's own credentials come from the standard AWS chain (instance role, env vars); customer credentials are short-lived STS sessions, never stored. |
| Permissions in the customer role | Grow per increment. 4a grants none (verification needs only `sts:AssumeRole`). Each later increment adds a versioned policy and the UI asks owners to update the stack. |
