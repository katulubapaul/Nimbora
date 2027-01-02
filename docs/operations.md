# Operating Nimbora: keys, backups, upgrades, account recovery

This guide is for the person running a Nimbora instance with Docker Compose
(`deploy/compose`). Commands run from the repository root.

## Keys you must keep

| Setting | What it protects | If you lose it |
|---|---|---|
| `NIMBORA_SECRETS_KEY` | Every secret variable, webhook URL and signing secret, and organization AI endpoint key (they are encrypted with per-organization keys, which are encrypted with this one) | **They cannot be recovered.** Nimbora keeps working, but those values must be entered again; deployments of environments with secrets fail until then. |
| `NIMBORA_SECRET_KEY` | Sign-in sessions and other signed values | Everyone is signed out; nothing else is lost. |
| `POSTGRES_PASSWORD`, `NIMBORA_APP_DB_PASSWORD` | Database access | Reset them in Postgres and in `.env`. |
| `NIMBORA_REGISTRY_PASSWORD`, `NIMBORA_DEPLOY_AGENT_TOKEN` | The image registry and the deploy agent | Set new values and restart. |

Store a copy of `deploy/compose/.env` (or at least `NIMBORA_SECRETS_KEY`) somewhere other than
the Nimbora host, for example a password manager. A database backup without the secrets key
restores everything except the secret values.

Changing `NIMBORA_SECRETS_KEY` is not supported yet (key rotation is planned): a new key cannot
read what the old one encrypted.

## What to back up

| Data | Where | Needed? |
|---|---|---|
| PostgreSQL | volume `postgres-data` | **Yes.** Users, organizations, projects, releases, variables (encrypted), audit log, plans. |
| `.env` | `deploy/compose/.env` | **Yes** (the keys above). |
| Build logs and plan files | volume `artifacts` | Recommended. Without it, old build logs and unapplied plans are gone; releases still deploy. |
| Images | volume `registry-data` | Recommended. Without it, releases must be rebuilt before they can be deployed or rolled back locally. |
| OpenTofu state for AWS | the S3 state bucket in each connected AWS account | Kept in your AWS account, not on the host. Enable versioning on it (the CloudFormation template does). |
| Temporal, Valkey, caches | `temporal-data`, `valkey-data`, `build-work`, `buildkit-cache`, `infra-work`, `trivy-cache`, `caddy-*` | No. Workflows that were running during a restore may need to be started again. |

## Back up

```bash
cd deploy/compose
# Database: a consistent dump while Nimbora runs.
docker compose exec -T postgres pg_dump -U nimbora -d nimbora -Fc > nimbora-$(date +%F).dump
# Build logs and plans, and images (optional; stop the registry for a consistent copy of it).
docker run --rm -v nimbora_artifacts:/data -v "$PWD":/out alpine \
  tar -czf /out/artifacts-$(date +%F).tgz -C /data .
docker run --rm -v nimbora_registry-data:/data -v "$PWD":/out alpine \
  tar -czf /out/registry-$(date +%F).tgz -C /data .
```

Volume names carry the Compose project name (`nimbora_` when run from `deploy/compose` with the
default project name); check with `docker volume ls`. Keep backups off the host, and test a
restore now and then.

## Restore

On a new host (or after removing the old volumes), with the same `.env`:

```bash
cd deploy/compose
docker compose up -d postgres
docker compose exec -T postgres pg_restore -U nimbora -d nimbora --clean --if-exists < nimbora-2027-01-02.dump
docker run --rm -v nimbora_artifacts:/data -v "$PWD":/in alpine tar -xzf /in/artifacts-2027-01-02.tgz -C /data
docker run --rm -v nimbora_registry-data:/data -v "$PWD":/in alpine tar -xzf /in/registry-2027-01-02.tgz -C /data
docker compose up -d
```

The `migrate` service then applies any newer migrations. Running apps are not part of the
backup: redeploy local environments from their live release (Deploy, or
`nimbora rollback <project> <env> --release <live version>`). Environments on AWS keep running;
their state is in your AWS account.

## Upgrade

1. Back up (above).
2. Read `CHANGELOG.md` for the versions you skip; it notes anything to do by hand.
3. Fetch the new version and restart:

   ```bash
   git fetch --tags && git checkout v0.2.0     # the version you want
   cd deploy/compose && docker compose up -d --build
   ```

   The `migrate` service applies database migrations before the API and worker start. If a
   migration fails, the API does not start; restore the backup to go back.
4. Check `http://<host>:3000/status` and that `docker compose ps` shows everything healthy.

Downgrading is not supported: restore the backup taken before the upgrade instead.

## Account recovery

Nimbora does not send email yet, so there is no "forgot password" link. An operator resets a
password from the host:

```bash
cd deploy/compose
docker compose exec api python -m nimbora.admin reset-password alice@example.com
# asks for the new password twice (hidden); or pipe it:  echo '…' | docker compose exec -T api …
```

This signs the user out of every session. Add `--revoke-tokens` when the account may be
compromised: it also revokes all of the user's API tokens. Both are recorded in the audit log
as `user.password_reset` by the system. Users who signed up with GitHub can always sign in with
GitHub instead.
