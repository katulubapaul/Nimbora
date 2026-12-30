# Connecting AWS accounts

Nimbora works in AWS accounts by assuming an IAM role the account owner creates. It never asks for
access keys and never stores customer credentials: each operation gets a short-lived STS session.

> **Verification status:** connection verification is tested against a simulated STS that
> speaks the real protocol, checks SigV4 signatures, and evaluates trust policies, including the
> `sts:ExternalId` condition. Infrastructure plans run the real OpenTofu and AWS provider against
> moto, an AWS emulator. The CloudFormation template is checked with `cfn-lint`. None of it has
> been **verified against real AWS** yet, including the IAM policies' tag conditions. The first operator to set it up should run the
> checklist at the end and report the results in an issue.

## 1. Nimbora's own AWS identity (instance operator)

Nimbora's worker needs an AWS identity of its own: the principal that customer roles trust. It
needs no IAM permissions other than `sts:AssumeRole` on customer roles: all work in a customer
account happens with that account's role. Use a
dedicated role. For example, on EC2, give the instance a role named `nimbora-worker` with:

```json
{
  "Version": "2012-10-17",
  "Statement": [
    { "Effect": "Allow", "Action": "sts:AssumeRole", "Resource": "arn:aws:iam::*:role/NimboraAccess-*" }
  ]
}
```

Then set:

| Variable | Where | Value |
|---|---|---|
| `NIMBORA_AWS_PRINCIPAL_ARN` | API and worker | The role (or user) ARN above, e.g. `arn:aws:iam::111111111111:role/nimbora-worker` |
| AWS credentials | **worker only** | Standard AWS chain: instance role, or `AWS_ACCESS_KEY_ID` / `AWS_SECRET_ACCESS_KEY` / `AWS_SESSION_TOKEN` |
| `NIMBORA_AWS_STS_REGION` | worker (optional) | Regional STS endpoint to use (default `us-east-1`) |

With Compose, add `-f deploy/compose/docker-compose.aws.yml` to pass credentials to the worker
only. The API never calls AWS (enforced by an import-linter contract).

Trust policies name a role ARN. If your worker runs with that role's sessions (instance roles,
`AssumeRole`), AWS matches them to the role. Long-lived IAM user keys work too, but avoid them.

## 2. Connect an account (organization admin or owner)

1. **Organization → Cloud → Connect an AWS account.** Choose a name and default region.
   Nimbora generates an external ID for the connection.
2. Download the CloudFormation template and run the two commands shown, or create the role by
   hand with the trust policy shown. The role trusts only Nimbora's principal, and only with the
   external ID. Template `4b-1` also creates the bucket that holds Nimbora's OpenTofu state
   (versioned, encrypted, private, TLS only, kept if the stack is deleted) and lets the role:
   - read and write objects in that bucket;
   - describe EC2 resources (read-only);
   - create VPCs, subnets, internet gateways, and route tables only when tagged
     `managed-by=nimbora`, and change or delete only resources carrying that tag.

   Template `4c-1` adds an ECS task execution role (it can only pull images from `nimbora/*`
   repositories and write to `/nimbora/*` log groups) and lets Nimbora's role manage load
   balancers, ECS, ECR, and logs named `nimbora-*`, plus security groups in its networks.

   Template `4d-1` adds a KMS key for database passwords and lets Nimbora's role manage RDS
   instances named `nimbora-*`. Nimbora's role cannot read the passwords; only the ECS task
   execution role can, when it starts an app's task.

   Template `4e-1` adds S3 buckets named `nimbora-site-*`, CloudFront distributions tagged
   `managed-by=nimbora`, and lets the role read its own tags (verification uses the
   `nimbora-template` tag from now on).

   Later increments add permissions in new template versions. To update, run the same
   `aws cloudformation deploy` command with the new template, then verify again.
3. Paste the role ARN and choose **Verify connection**.

Verification runs on the worker:

1. `AssumeRole` with the external ID (15-minute session);
2. `GetCallerIdentity` with that session, checked against the account in the ARN;
3. `AssumeRole` **without** the external ID, which must be refused. If it succeeds, any other
   Nimbora customer could point Nimbora at your role (the confused-deputy problem), so Nimbora
   refuses the connection until the trust policy requires the external ID.

## 3. Networks (Phase 4b)

On the connection page, **Plan network** picks a region and a private address range. Nimbora's
worker runs `tofu plan` with the connection's role and shows what will change. Nothing changes
in AWS until someone approves: another admin or owner, or the requester if they are the only
one (after typing the stack name). Approval applies exactly the saved plan. Destroying a network
works the same way, after typing its name.

The network has two public and two private subnets across two availability zones, an internet
gateway, and route tables. There is **no NAT gateway**, so there are no hourly charges for an
idle network. Removing the connection is refused while a network exists.

## 4. Apps on ECS (Phase 4c)

Plan the network with **Load balancer for apps** (one internet-facing ALB and an ECS cluster
per network, about $16 per month for the load balancer). Then, on an environment, choose **Run
on AWS instead**: Nimbora plans an image repository, a log group, a listener port on the load
balancer, and an ECS service for that environment. After approval, deployments of the
environment go to ECS:

1. the worker copies the release image from Nimbora's registry into ECR (same digest);
2. it registers a task definition (0.25 vCPU, 512 MiB, the image pinned by digest);
3. it updates the service and waits for ECS's rollout. If the new tasks fail, ECS's circuit
   breaker rolls back and the previous release keeps serving.

The app is reachable at `http://<load balancer DNS name>:<port>/`. It is **plain HTTP** until
custom domains with HTTPS arrive in Phase 5. Tasks run in public subnets with public IPs (there
is no NAT gateway) and accept traffic only from the load balancer.

## 5. Databases (Phase 4d)

On an environment that runs on AWS, **Add PostgreSQL** plans an RDS instance in the network's
private subnets (encrypted, not public, 7-day backups, about $13 per month for micro). AWS
creates the password and stores it in Secrets Manager. On the next deployment the app receives
`PGHOST`, `PGPORT`, `PGDATABASE`, `PGUSER`, `PGSSLMODE=require`, and `PGPASSWORD`. Deleting the
database keeps a final snapshot.

Variables you set on the environment (Phase 5a) apply on the next deployment: plain ones are in
the task definition; with template `5a-1` or later, secrets are written to the Secrets Manager
secret `nimbora/<environment id>/app` in your account (encrypted with the connection's KMS key)
and the task definition references the exact version. Older roles can deploy plain variables;
deployments with secrets fail and ask you to update the stack. Destroying the app's AWS
resources schedules that secret for deletion with a 7-day recovery window.

## 6. Static sites (Phase 4e)

For environments whose builds are static (HTML, CSS, JavaScript), **Host as a static site on
AWS** plans a private S3 bucket and a CloudFront distribution. Deploying uploads the release's
files to `releases/v<N>/` and points CloudFront at them; rolling back points it at an earlier
release. The site is served over HTTPS at `https://<id>.cloudfront.net/`. CloudFront takes a few
minutes to deploy a new distribution.

## 7. Drift

Every day, and when someone chooses **Check for drift**, the worker compares each stack with AWS
without changing anything. Differences are listed on the connection page and recorded in the
audit log. **Plan again to restore** plans the stack with Nimbora's settings; it needs approval
like any change.

Redis (ElastiCache) is not available yet: it could not be tested.

## Manual verification checklist (real AWS)

1. With `NIMBORA_AWS_PRINCIPAL_ARN` set and worker credentials in place, the Cloud page offers
   **Connect an AWS account**.
2. The downloaded template deploys with the shown command, and the second command prints the
   role ARN.
3. **Verify connection** reaches **verified** and shows the right account ID.
4. Removing the `sts:ExternalId` condition from the role's trust policy, then verifying again,
   fails with the confused-deputy message.
5. Changing the external ID in the trust policy fails with "could not assume the role".
6. Verifying with the worker's credentials removed fails with "no AWS credentials on its worker".
7. CloudTrail in the customer account shows `AssumeRole` calls with the session name
   `nimbora-verify-…` and, apart from an S3 `HeadBucket` on the state bucket, no other calls.
8. After deploying template `4b-1`, **Plan network** shows 12 resources to add, approving
   applies them, and the VPC appears in the console with the tag `managed-by=nimbora`.
9. Planning again with the same range reports no changes.
10. Trying to delete an untagged VPC with the role (for example with the AWS CLI and the role's
    session) is denied.
11. **Destroy** removes all 12 resources; the state bucket remains.
12. After updating to template `4c-1` and verifying again, plan a network with the load balancer
    option; the ALB appears and is reachable on no port yet.
13. **Run on AWS instead** on an environment, approve, and deploy a build: the image appears in
    ECR under `nimbora/…` with tag `r1`, the ECS service reaches one running task, and the URL
    answers.
14. Deploy a build whose app exits at startup: the deployment fails, ECS rolls back, and the URL
    still serves the previous release.
15. The task has no task role, and its security group admits only the load balancer.
16. After updating to template `5a-1` and verifying again, add a secret and a plain variable to
    an environment on ECS and deploy: the secret `nimbora/<environment id>/app` exists, uses the
    `alias/nimbora-secrets-…` key, the task definition shows the plain variable and only a
    `valueFrom` for the secret, and the running app sees both values.
17. With Nimbora's role session, `secretsmanager:GetSecretValue` on that secret is denied.
18. Destroying the app's AWS resources schedules the secret for deletion (7 days).
16. After updating to `4d-1`, **Add PostgreSQL** creates an instance with a managed secret; the
    next deployment's app can connect using only the `PG*` variables.
17. With the role's own session, `secretsmanager:GetSecretValue` on that secret is denied.
18. Deleting the database leaves a snapshot named `nimbora-…-final-…`.
19. After updating to `4e-1`, verifying records template `4e-1`.
20. **Host as a static site**, deploy a static build: the CloudFront URL serves it over HTTPS;
    the S3 object URL is denied; an HTTP request to the bucket is denied.
21. Roll back: the old version is served after the invalidation finishes.
22. A drift check right after applying any stack reports "Matches AWS" (if not, report the
    listed attributes in an issue: they may need to join the not-drift list).
23. Change a tag on the VPC in the console; the next check reports it; **Plan again to
    restore** removes the change.
