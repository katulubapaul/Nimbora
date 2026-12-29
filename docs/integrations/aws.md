# Connecting AWS accounts

Nimbora works in AWS accounts by assuming an IAM role the account owner creates. It never asks for
access keys and never stores customer credentials: each operation gets a short-lived STS session.

> **Verification status:** Nimbora's AWS code is tested against a simulated STS. The simulation
> speaks the real protocol, checks SigV4 signatures, and evaluates trust policies, including the
> `sts:ExternalId` condition. The CloudFormation template is checked with `cfn-lint`. None of it
> has been **verified against real AWS** yet. The first operator to set it up should run the
> checklist at the end and report the results in an issue.

## 1. Nimbora's own AWS identity (instance operator)

Nimbora's worker needs an AWS identity of its own: the principal that customer roles trust. In
Phase 4a it needs no IAM permissions other than `sts:AssumeRole` on customer roles. Use a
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
   external ID. In Phase 4a it grants **no permissions**. Later increments add a versioned
   policy and ask you to update the stack.
3. Paste the role ARN and choose **Verify connection**.

Verification runs on the worker:

1. `AssumeRole` with the external ID (15-minute session);
2. `GetCallerIdentity` with that session, checked against the account in the ARN;
3. `AssumeRole` **without** the external ID, which must be refused. If it succeeds, any other
   Nimbora customer could point Nimbora at your role (the confused-deputy problem), so Nimbora
   refuses the connection until the trust policy requires the external ID.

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
   `nimbora-verify-…` and no other API calls.
