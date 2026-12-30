# Phase 4c: Deploying to ECS on Fargate

## Decisions taken for this increment (change via spec update)

| Question | Decision |
|---|---|
| How images reach AWS | The worker copies each release from Nimbora's registry into an ECR repository in the customer account through the ECR API (no Docker daemon). The digest stays the same, so the release is still pinned. Tag `r<version>`, tags immutable. |
| Load balancer | Optional part of the network (a checkbox when planning it, about $16 per month). One ALB per network. Each AWS environment gets its own listener port (10001–10999). |
| URL | `http://<load balancer DNS name>:<port>/`, **HTTP only**, labelled as such. HTTPS and custom domains come in Phase 5. |
| Moving an environment to AWS | "Run on AWS" plans a *service stack* for the environment (ECR repository, log group, security group, target group, listener, ECS service). It needs approval like any infrastructure change. After that, every deployment of the environment goes to ECS. |
| Deployments | Image updates (register a task definition, update the service) use the AWS API, not OpenTofu. They follow the environment's protection setting, like 3c. OpenTofu ignores the service's task definition, desired count, and load balancer container port. |
| Rollout | ECS rolling update with the deployment circuit breaker and automatic rollback. Nimbora waits until the rollout is `COMPLETED` (success) or `FAILED` (ECS rolls back by itself, so the previous release keeps serving), up to 20 minutes. |
| Sizing | 0.25 vCPU and 512 MiB per environment, one task. Tasks run in public subnets with public IPs (no NAT); their security group accepts traffic only from the load balancer. |
| Health check | `GET /` on the container port; any status below 500 is healthy (same rule as the local target). |
| Role template | `4c-1`: adds a task execution role (pulls only `nimbora/*` ECR repositories, writes only `/nimbora/*` logs) and permissions for ECR, ECS, ELB, CloudWatch Logs, and security groups, scoped by name prefix or the `managed-by=nimbora` tag. Also fixes `4b-1`: EC2 create actions now allow tagged *parents* (VPC, route table) separately from the new, tagged resource, as IAM evaluates each resource in a request. |
| Deleting environments | Refused while the environment has a service stack with resources. Destroy the service stack first (typed confirmation and approval). |

## Requirements

### R1: Network with a load balancer
1. Planning a network can include "load balancer for apps". The network then also has an
   internet-facing ALB, its security group (ports 10001–10999 from anywhere; egress only to the
   VPC), and an ECS cluster.

### R2: Run an environment on AWS
1. Members with `infra:write` choose a connection and region whose network has a load balancer.
   Nimbora allocates the next free listener port and plans the service stack.
2. Once applied, the environment's status shows "AWS (<region>)" and its URL.

### R3: Deploy, redeploy, roll back on ECS
1. A deployment to an AWS environment:
   1. copies the release image into the environment's ECR repository (skipped if present);
   2. registers a task definition with the image pinned by digest, the release's port, the
      task execution role, and logs to the environment's log group;
   3. updates the service (task definition, one task, load balancer container port);
   4. waits for the rollout.
2. `COMPLETED` marks the deployment succeeded and the release live. `FAILED`, a timeout, or an
   error marks it failed. ECS keeps (or rolls back to) the previous task definition.
3. Rollbacks redeploy an earlier release; its image is already in ECR.

### R4: Safety
1. Every AWS call uses a 1-hour session for the connection's role, never stored.
2. Images are read only from Nimbora's registry and must match the release digest; the ECR copy
   is checked by digest.
3. Only the worker talks to AWS and the registry for this.

## Design summary
- `infra`: new stack kind `service` (`environment_id`, `label`); module `aws_service`; the
  network module gains `load_balancer`. `infra.service.aws_target_for(env)` gives deployments
  what they need (from stack outputs), so `deployments` never reads infra models.
- `deployments`: `DeployRelease` asks `prepare` for the target; AWS targets run `aws_push`,
  `aws_update`, `aws_wait`. `aws_images.py` copies images (OCI distribution API from the
  registry, ECR layer upload API to AWS); `aws_ecs.py` registers task definitions and reads
  rollouts.
- **Verification:** integration tests run real OpenTofu and the AWS provider against moto for
  EC2, ELB, ECS, ECR, Logs, S3, and STS, and a real registry (distribution 3.1.5) with htpasswd.
  moto does not start tasks or move rollouts, so tests set the rollout result in moto's backend.
  Not verified against AWS.

## Tasks

- [x] 1. Role template `4c-1`: task execution role, `nimbora-apps` policy (ELB, ECS, ECR, Logs
  limited to Nimbora's names; `iam:PassRole` only for the execution role to ECS tasks), security
  group actions, the parent-VPC fix for EC2 create actions. Verification detects `4c-1` through
  `iam:GetRole` on the execution role.
- [x] 2. Network module: optional ALB (security group, ports 10001–10999), ECS cluster.
- [x] 3. Service module `aws_service`: ECR repository (immutable tags, scan on push, keep 30),
  log group (30 days), task security group (from the ALB only), target group, listener, placeholder
  task definition, ECS service with circuit breaker and rollback.
- [x] 4. `infra`: stack kind `service` (migration 0008: `label`, `environment_id`,
  `listener_port`, partial unique indexes), service plans, port allocation, `aws_target_for`,
  guards (environment deletion, network destroy, removing the load balancer).
- [x] 5. `deployments`: AWS branch in `DeployRelease` (`aws_deploy`, `aws_wait`),
  `aws_images.py` (OCI registry → ECR layer upload, digests checked, indexes supported, root
  images refused), `aws_ecs.py`; status shows the target and URL.
- [x] 6. Tests: `tests/integration/test_ecs_deployments.py` (3 tests: deploy as an index,
  task definition contents, a failed rollout keeping the previous release, redeploy, rollback,
  root images, guards, template and load balancer requirements), unit tests for the template
  and rollout states. CI installs the registry binary (checksum-verified).
- [x] 7. Web: load balancer option on network plans, apps on the connection page, "Run on AWS
  instead" on environments, AWS target and HTTP-only note on the environment card.
- [x] 8. Docs.

## Verification notes

- The real OpenTofu and AWS provider create the load balancer, cluster, and service stack in
  moto; deployments push to moto's ECR and update moto's ECS service through boto3. moto never
  runs tasks, so tests and the walkthrough play rollouts (completed, or failed with rollback).
  Whether tasks start, pass health checks, and pull from ECR with the execution role has **not**
  been verified on AWS.
- Browser walkthrough: 8/8 (network with load balancer, service plan, deploy to ECS, URL).
- The walkthrough found that the rollout check treated a brief lag in ECS's deployment list as a
  rollback. It now waits unless the service points at another revision.
- The Compose smoke test does not deploy to ECS: rollouts need the in-process controller.
- Known gap: when an environment moves to AWS, a container it had on the local Docker host keeps
  running until the environment's local deployment is cleaned up by hand.
