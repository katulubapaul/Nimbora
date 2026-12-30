# Phase 5a: Environment variables and secrets

## Decisions (change via spec update)

| Question | Decision |
|---|---|
| Storage | Variables live in Nimbora's database per environment. Secret values are envelope-encrypted: AES-256-GCM with a data key per organization, wrapped by the instance key `NIMBORA_SECRETS_KEY` (32 random bytes, base64). The ciphertext is bound to organization, environment, and name (associated data), so it cannot be copied to another variable. A KMS-held instance key is Phase 7. |
| Reading secrets | Nobody reads a secret back through the API or UI, not even its author: it is write-only (replace or delete). Plain variables are shown. |
| Who decrypts | Only the worker, at deployment time. An import-linter contract keeps decryption code out of the API side. |
| Delivery, local Docker | The worker sends the values to the deploy agent with the deployment; the agent sets them as container environment. Anyone with root on the host can read them (as with any container env); documented. |
| Delivery, ECS | Plain variables go into the task definition. Secrets go into one AWS Secrets Manager secret per environment (`nimbora/<environment>/app`), encrypted with the connection's KMS key, written by the worker through the API (never through OpenTofu, so never in state). The task definition references each key; ECS injects them at task start. |
| When changes apply | On the next deployment (the UI says so). Releases stay immutable images; variables are environment configuration. |
| Names | `^[A-Z_][A-Z0-9_]{0,127}$`. Reserved: `PORT`, `PG*` when a database is attached, and prefixes `NIMBORA_`, `AWS_`, `ECS_`. Up to 200 variables, 32 KiB per value, 64 KiB per environment. |
| Permissions | `environment:read` lists names and plain values; `variables:write` (developers and up, token-scopable) sets and deletes. |
| Role template | `5a-1`: Nimbora's role may create and update secrets named `nimbora/*`; the task execution role may read them (decryption only with the connection's key). Destroying an app's AWS resources deletes its secret (7-day recovery window). |

## Tasks
- [x] 1. `core/crypto.py` (envelope encryption), setting `secrets_key`.
- [x] 2. Module `nimbora.modules.variables`: models (migration 0011, RLS), service, router; worker-only `runtime.py` for decryption.
- [x] 3. Local delivery through the agent (validated again by the agent).
- [x] 4. ECS delivery through Secrets Manager; template `5a-1`; secret removed with the app's stack.
- [x] 5. Web: Variables on the environment card.
- [x] 6. Tests and docs.
