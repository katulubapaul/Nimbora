# Phase 4d: PostgreSQL for apps on AWS

## Decisions taken for this increment (change via spec update)

| Question | Decision |
|---|---|
| Scope | PostgreSQL on RDS only. **Redis (ElastiCache), static sites (S3 + CloudFront), and drift detection move to 4e.** moto could not create an ElastiCache replication group and hung deleting a cache cluster, so Redis could not be tested honestly. |
| Password | AWS generates it and keeps it in Secrets Manager (`manage_master_user_password`), encrypted with a KMS key per connection. It never passes through Nimbora, OpenTofu state, or the task definition. ECS injects it into the app at task start. |
| How the app connects | Standard libpq variables: `PGHOST`, `PGPORT`, `PGDATABASE`, `PGUSER`, `PGSSLMODE=require`, and `PGPASSWORD` (an ECS secret). Most PostgreSQL drivers read them without code changes. |
| Size and safety | `db.t4g.micro` by default (micro, small, or medium), 20 GB gp3 (grows up to 2x automatically; 20–1000 GB), PostgreSQL 17 or 16, encrypted, private subnets, not public, single AZ, 7-day backups, final snapshot kept on delete. Storage cannot shrink; versions cannot go down. |
| Network access | A database security group admitting TCP 5432 only from the environment's app tasks. |
| Role template | `4d-1`: a KMS key (rotation on, retained) and alias for database passwords; `nimbora-databases` policy (RDS named `nimbora-*`, creating the RDS-managed secret, using the key); the task execution role may read `rds!db-*` secrets but decrypt only with this key; service-linked role creation for ECS, ELB, and RDS (also needed by 4c on new accounts). Verification detects `4d-1` with `kms:DescribeKey` on the alias. Nimbora's role cannot read secret values. |
| Order of teardown | The app's stack cannot be destroyed while its database exists; the environment cannot be deleted while either exists. |

## Requirements
1. Members with `infra:write` add PostgreSQL to an environment that runs on AWS, choosing size,
   version, and storage. It is planned and approved like other infrastructure.
2. After apply, the next deployment passes the connection settings to the app.
3. Deleting the database needs the stack name typed and approval, and keeps a final snapshot.
   Later deployments no longer pass database settings.

## Tasks
- [x] 1. Role template `4d-1` and verification detection.
- [x] 2. OpenTofu module `aws_postgres`; `aws_service` outputs its task security group.
- [x] 3. Stack kind `postgres` (migration 0009), `request_postgres_plan`, guards,
  `aws_target_for` returns the database.
- [x] 4. Task definitions get libpq variables and the password as an ECS secret reference.
- [x] 5. Tests: `tests/integration/test_postgres.py` (2 tests, real OpenTofu against moto RDS,
  EC2, Secrets Manager, KMS); unit tests for the template and the secret reference. The ingress
  assertion was mutation-checked: adding a `0.0.0.0/0` rule makes the test fail.
- [x] 6. Web: Database section on AWS environments; databases on the connection page.
- [x] 7. Docs.

## Verification notes
- Browser walkthrough: 11/11 (the 4c flow plus planning, approving, and using a database).
- moto creates the instance, its managed secret, and the final snapshot, but runs no database:
  whether apps connect, and whether ECS can read the secret with the execution role, is **not
  verified on AWS**.
