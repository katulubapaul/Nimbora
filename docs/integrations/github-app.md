# Connecting GitHub (GitHub App)

Each Nimbora instance uses its own GitHub App, created by the instance operator. Nimbora never
asks users for personal access tokens. The same App connects repositories and, from Phase 3d,
lets people sign in with GitHub.

> **Verification status:** Nimbora's GitHub code is tested against a simulated GitHub API that
> checks JWT signatures, tokens, and request shapes. It has **not yet been verified against
> github.com**. The first operator to set it up should run the checklist at the end and report
> the results in an issue.

## 1. Create the App

GitHub → Settings → Developer settings → GitHub Apps → **New GitHub App** (under your
organization if the App should belong to it).

| Setting | Value |
|---|---|
| GitHub App name | e.g. `nimbora-acme` (the slug becomes `NIMBORA_GITHUB_APP_SLUG`) |
| Homepage URL | Your Nimbora URL |
| Callback URLs | `https://<nimbora-web>/integrations/github/callback` **first**, then `https://<nimbora-web>/auth/github/callback` (sign-in) |
| Request user authorization (OAuth) during installation | **On** (required: Nimbora verifies who installed the App) |
| Setup URL | `https://<nimbora-web>/integrations/github/callback` |
| Redirect on update | On |
| Webhook URL | `https://<nimbora-api>/api/v1/integrations/github/webhook` |
| Webhook secret | A random value (`python3 -c "import secrets; print(secrets.token_urlsafe(32))"`) |
| Repository permissions | **Contents: Read-only**, **Metadata: Read-only**. Nothing else. |
| Account permissions | **Email addresses: Read-only** (sign-in reads the verified primary email). Nothing else. |
| Subscribe to events | **Push** (installation events are sent automatically) |
| Where can this App be installed? | "Only on this account" unless you host Nimbora for others |

After creating it: generate a **private key** (PEM) and a **client secret**.

## 2. Configure Nimbora

Set these on the API and the worker (in Compose, in `deploy/compose/.env`):

```bash
NIMBORA_GITHUB_APP_ID=123456
NIMBORA_GITHUB_APP_SLUG=nimbora-acme
NIMBORA_GITHUB_CLIENT_ID=Iv23li...
NIMBORA_GITHUB_CLIENT_SECRET=...
NIMBORA_GITHUB_WEBHOOK_SECRET=...
# One line, with literal \n between PEM lines:
NIMBORA_GITHUB_PRIVATE_KEY="-----BEGIN RSA PRIVATE KEY-----\nMIIE...\n-----END RSA PRIVATE KEY-----\n"
```

For sign-in, also set `NIMBORA_PUBLIC_WEB_URL` to the web app's URL (Compose defaults to
`http://localhost:3000`). Sign-in stays off without it.

GitHub Enterprise Server: also set `NIMBORA_GITHUB_API_URL=https://<host>/api/v3` and
`NIMBORA_GITHUB_WEB_URL=https://<host>`. Production refuses non-HTTPS GitHub URLs.

GitHub must be able to reach the webhook URL. For a local instance, use a tunnel, or skip
webhooks (only push tracking needs them; analysis still works).

## 3. Connect an organization

An owner or admin opens **Organization → Integrations → Connect GitHub**, installs the App on
the chosen repositories, and returns to Nimbora. Then, on a project page, pick a repository and
branch, and choose **Analyze source**.

## How Nimbora uses the App

- **Installation linking:** the install callback is accepted only with a single-use state
  issued to the same signed-in user. GitHub must also confirm, through that user's OAuth token,
  that the user can access the installation. The OAuth token is then discarded.
- **Installation tokens:** they are minted from the App key for each operation and never stored.
- **Repository access:** Nimbora reads repository metadata and downloads commit tarballs. It
  never writes to repositories.
- **Webhooks:** each delivery is verified with HMAC-SHA256 and deduplicated by delivery ID.
- **Sign-in:** the OAuth web flow with a single-use state bound to the browser by a cookie and
  PKCE (S256). Nimbora reads the GitHub user and emails once, then discards the token. Accounts
  are matched by GitHub's numeric user ID. An existing Nimbora account with the same email is
  never linked automatically; its owner links GitHub from Settings.

## Manual verification checklist (real GitHub)

1. `Connect GitHub` redirects to GitHub, and installing returns to Nimbora with "GitHub is connected".
2. Editing `installation_id` in the callback URL to another installation is refused.
3. The repository list on a project shows exactly the repositories granted to the App.
4. Choosing a repository and running **Analyze source** succeeds, and the snapshot shows the
   branch head commit.
5. A push to the tracked branch updates "Last push" on the project (webhook delivered and verified).
6. Suspending the App on GitHub marks the installation **suspended** in Nimbora.
7. Uninstalling the App marks it **deleted**.
8. **Continue with GitHub** on the sign-in page returns to Nimbora signed in (a new account gets
   your verified primary email).
9. With a password account using the same email, **Continue with GitHub** is refused with a
   message; **Settings → Link GitHub** then links it, and GitHub sign-in works.
10. Opening a copied `/auth/github/callback?...` URL in another browser is refused.
