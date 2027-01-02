# Nimbora CLI

`nimbora` deploys, rolls back, reads logs, and manages variables through the Nimbora API. It
authenticates with an API token, so it can do exactly what the token's scopes allow. Approving
deployments and infrastructure plans stays in the web app: tokens never get those permissions.

## Install

```bash
pipx install ./apps/cli        # or: uv tool install ./apps/cli
```

## Sign in

Create a token in the web app (Organization → API tokens) with the scopes you need, then:

```bash
nimbora login --url https://nimbora.example.com --org acme   # prompts for the token (hidden)
echo "$NIMBORA_TOKEN" | nimbora login --url https://nimbora.example.com --token-stdin
```

The URL and token are saved to `~/.config/nimbora/config.json` (mode 0600; `NIMBORA_CONFIG`
or `XDG_CONFIG_HOME` move it). In CI, set `NIMBORA_URL`, `NIMBORA_TOKEN`, and `NIMBORA_ORG`
instead; no file is needed. The token is never accepted as a command-line argument. Plain
`http://` is refused except for `localhost`.

## Commands

```bash
nimbora whoami
nimbora orgs
nimbora projects
nimbora envs web
nimbora builds list web
nimbora builds start web --follow          # build the current source, print the log
nimbora builds log web <build-id> --follow
nimbora status web production
nimbora releases web production
nimbora deployments web production
nimbora deploy web production --build <build-id> --wait
nimbora rollback web production --release v3 --wait
nimbora vars list web production
nimbora vars set web production LOG_LEVEL --value info
nimbora vars set web production API_KEY --secret < key.txt   # or a hidden prompt
nimbora vars unset web production LOG_LEVEL
nimbora logs web production --since 15m --search error
```

Add `--json` to any command for machine-readable output. Exit codes: `0` success, `1` an
error (the API's message is printed), `2` usage, `3` a build or deployment waited on with
`--wait`/`--follow` did not succeed. A deployment to a protected environment stops waiting
at `pending_approval` (exit 0): a person approves it in the web app.
