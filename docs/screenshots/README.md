# Screenshots

Taken by the headless-browser walkthroughs (Playwright, Chromium) against the production web
build, the real API (least-privilege database role), the worker, Temporal, Postgres, and Valkey.
Every walkthrough below was re-run on the same code (through Phase 7a) on 2027-01-02, and the check
counts are from that run.

What is simulated, not real:
- **AWS**: moto (an AWS emulator) with a simulated STS; OpenTofu runs for real against it.
  Nothing here was verified against real AWS ([checklist](../integrations/aws.md)).
- **GitHub**: a local fake GitHub API.
- **Docker** (local deployments): a simulated Docker Engine API behind the real deploy agent and Caddy.
- **Builds**: a stand-in for `buildctl` (real rootless BuildKit runs in CI's "Real builds" job).
- **AI**: fake OpenAI-compatible servers with scripted answers and tool calls; no real model.
- **Email and webhooks**: local receivers.

| Walkthrough | Checks | Uses AWS emulator |
|---|---|---|
| [Phase 2: sign-up, organizations, invitations, API tokens, audit log](#2-identity) | 23/23 |  |
| [Phase 3a: source upload, GitHub App connection, app detection](#3a-sources) | 9/9 |  |
| [Phase 3b: builds and cancelling a build](#3b-builds) | 8/8 |  |
| [Phase 3c: deploy, roll back, protected environment approval](#3c-deployments) | 12/12 |  |
| [Phase 3d: sign in with GitHub, account linking](#3d-github-signin) | 10/10 |  |
| [Phase 4a: AWS connection through an IAM role](#4a-aws-connection) | 9/9 | yes |
| [Phase 4b: OpenTofu network plan, approval, destroy](#4b-network-plan) | 13/13 | yes |
| [Phase 4c: an environment on ECS Fargate](#4c-ecs) | 8/8 | yes |
| [Phase 4d: PostgreSQL on RDS](#4d-postgres) | 11/11 | yes |
| [Phase 4e: static site on S3 + CloudFront, drift report](#4e-static-site-drift) | 7/7 | yes |
| [Phase 5a: variables and secrets (local and ECS)](#5a-variables) | 18/18 | yes |
| [Phase 5b: custom domain with HTTPS on AWS](#5b-domains) | 17/17 | yes |
| [Phase 5c: logs and metrics](#5c-logs-metrics) | 9/9 |  |
| [Phase 5d: notification channels and a firing alert](#5d-alerts) | 8/8 |  |
| [Phase 5e: vulnerability scan and blocked deploy](#5e-scanning) | 10/10 |  |
| [Phase 5f: AWS costs and budgets](#5f-costs) | 14/14 | yes |
| [Phase 6a: AI explanation of a failed build](#6a-ai-explanations) | 9/9 |  |
| [Phase 6b: environment assistant with proposals](#6b-assistant) | 16/16 |  |
| [Phase 6c: auto-approval policy](#6c-auto-approval) | 8/8 |  |
| [Phase 6d: an organization's own AI endpoint](#6d-org-ai-endpoint) | 10/10 |  |

## 2-identity

**Phase 2: sign-up, organizations, invitations, API tokens, audit log**

### project

![Phase 2: sign-up, organizations, invitations, API tokens, audit log: project](2-identity/1-project.png)

### invite

![Phase 2: sign-up, organizations, invitations, API tokens, audit log: invite](2-identity/2-invite.png)

### token

![Phase 2: sign-up, organizations, invitations, API tokens, audit log: token](2-identity/3-token.png)

### audit

![Phase 2: sign-up, organizations, invitations, API tokens, audit log: audit](2-identity/4-audit.png)

## 3a-sources

**Phase 3a: source upload, GitHub App connection, app detection**

### detected

![Phase 3a: source upload, GitHub App connection, app detection: detected](3a-sources/1-detected.png)

### integrations

![Phase 3a: source upload, GitHub App connection, app detection: integrations](3a-sources/2-integrations.png)

### github

![Phase 3a: source upload, GitHub App connection, app detection: github](3a-sources/3-github.png)

## 3b-builds

**Phase 3b: builds and cancelling a build**

### build

![Phase 3b: builds and cancelling a build: build](3b-builds/1-build.png)

### canceled

![Phase 3b: builds and cancelling a build: canceled](3b-builds/2-canceled.png)

## 3c-deployments

**Phase 3c: deploy, roll back, protected environment approval**

### deployed

![Phase 3c: deploy, roll back, protected environment approval: deployed](3c-deployments/1-deployed.png)

### rolled back

![Phase 3c: deploy, roll back, protected environment approval: rolled back](3c-deployments/2-rolled-back.png)

### pending

![Phase 3c: deploy, roll back, protected environment approval: pending](3c-deployments/3-pending.png)

### approved

![Phase 3c: deploy, roll back, protected environment approval: approved](3c-deployments/4-approved.png)

## 3d-github-signin

**Phase 3d: sign in with GitHub, account linking**

### github only

![Phase 3d: sign in with GitHub, account linking: github only](3d-github-signin/1-github-only.png)

### email exists

![Phase 3d: sign in with GitHub, account linking: email exists](3d-github-signin/2-email-exists.png)

### linked

![Phase 3d: sign in with GitHub, account linking: linked](3d-github-signin/3-linked.png)

## 4a-aws-connection

**Phase 4a: AWS connection through an IAM role**

### setup

![Phase 4a: AWS connection through an IAM role: setup](4a-aws-connection/1-setup.png)

### open role

![Phase 4a: AWS connection through an IAM role: open role](4a-aws-connection/2-open-role.png)

### verified

![Phase 4a: AWS connection through an IAM role: verified](4a-aws-connection/3-verified.png)

## 4b-network-plan

**Phase 4b: OpenTofu network plan, approval, destroy**

### plan

![Phase 4b: OpenTofu network plan, approval, destroy: plan](4b-network-plan/1-plan.png)

### network

![Phase 4b: OpenTofu network plan, approval, destroy: network](4b-network-plan/2-network.png)

### destroyed

![Phase 4b: OpenTofu network plan, approval, destroy: destroyed](4b-network-plan/3-destroyed.png)

## 4c-ecs

**Phase 4c: an environment on ECS Fargate**

### service plan

![Phase 4c: an environment on ECS Fargate: service plan](4c-ecs/1-service-plan.png)

### live on aws

![Phase 4c: an environment on ECS Fargate: live on aws](4c-ecs/2-live-on-aws.png)

## 4d-postgres

**Phase 4d: PostgreSQL on RDS**

### service plan

![Phase 4d: PostgreSQL on RDS: service plan](4d-postgres/1-service-plan.png)

### live on aws

![Phase 4d: PostgreSQL on RDS: live on aws](4d-postgres/2-live-on-aws.png)

### db plan

![Phase 4d: PostgreSQL on RDS: db plan](4d-postgres/3-db-plan.png)

### db ready

![Phase 4d: PostgreSQL on RDS: db ready](4d-postgres/4-db-ready.png)

## 4e-static-site-drift

**Phase 4e: static site on S3 + CloudFront, drift report**

### site plan

![Phase 4e: static site on S3 + CloudFront, drift report: site plan](4e-static-site-drift/1-site-plan.png)

### site live

![Phase 4e: static site on S3 + CloudFront, drift report: site live](4e-static-site-drift/2-site-live.png)

### drift

![Phase 4e: static site on S3 + CloudFront, drift report: drift](4e-static-site-drift/3-drift.png)

## 5a-variables

**Phase 5a: variables and secrets (local and ECS)**

### variables

![Phase 5a: variables and secrets (local and ECS): variables](5a-variables/1-variables.png)

### service plan

![Phase 5a: variables and secrets (local and ECS): service plan](5a-variables/2-service-plan.png)

### live on aws

![Phase 5a: variables and secrets (local and ECS): live on aws](5a-variables/3-live-on-aws.png)

## 5b-domains

**Phase 5b: custom domain with HTTPS on AWS**

### service plan

![Phase 5b: custom domain with HTTPS on AWS: service plan](5b-domains/2-service-plan.png)

### live on aws

![Phase 5b: custom domain with HTTPS on AWS: live on aws](5b-domains/3-live-on-aws.png)

### domain records

![Phase 5b: custom domain with HTTPS on AWS: domain records](5b-domains/4-domain-records.png)

### domain plan

![Phase 5b: custom domain with HTTPS on AWS: domain plan](5b-domains/5-domain-plan.png)

### domain live

![Phase 5b: custom domain with HTTPS on AWS: domain live](5b-domains/6-domain-live.png)

## 5c-logs-metrics

**Phase 5c: logs and metrics**

### logs metrics

![Phase 5c: logs and metrics: logs metrics](5c-logs-metrics/1-logs-metrics.png)

### search

![Phase 5c: logs and metrics: search](5c-logs-metrics/2-search.png)

## 5d-alerts

**Phase 5d: notification channels and a firing alert**

### channels

![Phase 5d: notification channels and a firing alert: channels](5d-alerts/1-channels.png)

### firing

![Phase 5d: notification channels and a firing alert: firing](5d-alerts/2-firing.png)

## 5e-scanning

**Phase 5e: vulnerability scan and blocked deploy**

### findings

![Phase 5e: vulnerability scan and blocked deploy: findings](5e-scanning/1-findings.png)

### refused

![Phase 5e: vulnerability scan and blocked deploy: refused](5e-scanning/2-refused.png)

### live

![Phase 5e: vulnerability scan and blocked deploy: live](5e-scanning/3-live.png)

## 5f-costs

**Phase 5f: AWS costs and budgets**

### service plan

![Phase 5f: AWS costs and budgets: service plan](5f-costs/1-service-plan.png)

### live on aws

![Phase 5f: AWS costs and budgets: live on aws](5f-costs/2-live-on-aws.png)

### costs

![Phase 5f: AWS costs and budgets: costs](5f-costs/4-costs.png)

### env cost

![Phase 5f: AWS costs and budgets: env cost](5f-costs/5-env-cost.png)

## 6a-ai-explanations

**Phase 6a: AI explanation of a failed build**

### settings

![Phase 6a: AI explanation of a failed build: settings](6a-ai-explanations/1-settings.png)

### explained

![Phase 6a: AI explanation of a failed build: explained](6a-ai-explanations/2-explained.png)

## 6b-assistant

**Phase 6b: environment assistant with proposals**

### proposals

![Phase 6b: environment assistant with proposals: proposals](6b-assistant/1-proposals.png)

### approved

![Phase 6b: environment assistant with proposals: approved](6b-assistant/2-approved.png)

## 6c-auto-approval

**Phase 6c: auto-approval policy**

### policy

![Phase 6c: auto-approval policy: policy](6c-auto-approval/1-policy.png)

### auto

![Phase 6c: auto-approval policy: auto](6c-auto-approval/2-auto.png)

## 6d-org-ai-endpoint

**Phase 6d: an organization's own AI endpoint**

### endpoint

![Phase 6d: an organization's own AI endpoint: endpoint](6d-org-ai-endpoint/1-endpoint.png)

### answer

![Phase 6d: an organization's own AI endpoint: answer](6d-org-ai-endpoint/2-answer.png)

## CLI (Phase 7a)

The `nimbora` CLI is text, so here is a transcript of the installed binary against a real API
process: [cli-transcript.txt](cli-transcript.txt).
