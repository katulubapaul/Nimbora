# Phase 3d: Sign in with GitHub

## Decisions taken for this increment (change via spec update)

| Question | Decision |
|---|---|
| Which GitHub credentials | The instance's existing GitHub App (its client ID and secret). No second OAuth app. The App needs the account permission **Email addresses: read**. |
| Existing account with the same email | **Never linked automatically.** Sign-in is refused with a message to sign in with the password and link GitHub from Settings. Rejected: auto-linking on a verified email match (one compromised or recycled GitHub email would take over the Nimbora account). |
| Which email a new account gets | GitHub's primary email, only if GitHub reports it verified. Otherwise sign-up is refused. |
| Password-less accounts | Accounts created through GitHub have no password. They cannot unlink GitHub (that would lock them out). Setting a password for them is deferred. |
| Where the redirect goes | `NIMBORA_PUBLIC_WEB_URL` + `/auth/github/callback`, registered as an extra callback URL on the App. Without that setting, GitHub sign-in is off. |

## Requirements

### R1: Sign in and sign up
1. When GitHub sign-in is configured, the sign-in and sign-up pages offer "Continue with GitHub".
2. A GitHub account already linked to a Nimbora user signs that user in. Disabled users are refused.
3. An unlinked GitHub account creates a new Nimbora user with GitHub's verified primary email
   and display name, under the same rules as email sign-up: sign-up must be open, or the user
   is the first one, or an invitation for that email is presented (and is then accepted).
4. If a Nimbora user already has that email, nothing is created or linked (see decisions).

### R2: Linking and unlinking
1. A signed-in user can link one GitHub account from Settings. A GitHub account can be linked
   to at most one Nimbora user, and a user to at most one GitHub account.
2. A user with a password can unlink GitHub. Users without a password cannot.
3. Settings shows the linked GitHub login and when it was last used to sign in.

### R3: Flow security
1. The authorization request carries a random single-use `state` (stored server-side for 10
   minutes with the purpose and, for linking, the user) and a PKCE S256 challenge whose verifier
   never leaves the API.
2. The browser that started the flow must finish it: the web app binds `state` to an HttpOnly
   cookie and refuses callbacks whose state does not match (login CSRF).
3. Starting a flow is a POST (server action with the Origin check), never a GET.
4. The GitHub user token is used only to read the user and their emails, then discarded.
5. Start and callback are rate-limited per IP. Every outcome is audited (`auth.login`,
   `auth.signup`, `auth.login_failed` with a reason, `user.identity_link`,
   `user.identity_unlink`), with `method: github`.

## Design summary

- **Table** `user_identities` (migration 0005, not tenant-scoped like `users`): `user_id`,
  `provider` (`github`), `subject` (GitHub's numeric user ID, never the login, which can change),
  `login`, `created_at`, `last_login_at`. Unique (`provider`, `subject`) and (`user_id`, `provider`).
- **Code:** `nimbora.modules.identity.github_oauth` (authorize URL, code exchange with PKCE,
  `/user`, `/user/emails`); identity service functions for identities; `nimbora.api.github_signin`
  combines identity and orgs (invitations), like `onboarding.py`.
- **API:**
  - `GET /auth/providers` → `{github: bool}`
  - `POST /auth/github/start` `{invitation_token?}` → `{authorize_url, state}` (sign-in).
  - `POST /auth/github/callback` `{code, state}` → session plus `created` (sign-in or sign-up).
  - `POST /me/identities/github/start` → `{authorize_url, state}` (link; session only).
  - `POST /me/identities/github` `{code, state}` → link (session only; the state must have
    been issued to the same user).
  - `GET /me/identities` → `{has_password, identities}`; `DELETE /me/identities/github`.
- **Web:** server actions start the flow and set the state cookie; the route handler
  `/auth/github/callback` checks the cookie, calls the API, sets the session cookie, and
  redirects with a plain-language outcome.
- **Verification:** integration tests against the simulated GitHub (which now checks PKCE),
  unit tests for the web cookie handling, and a browser walkthrough. Not verified against
  github.com (same status as 3a).

## Tasks

- [x] 1. Settings (`public_web_url`, `github_signin_enabled`), migration 0005, `UserIdentity`.
- [x] 2. `github_oauth` client (authorize URL with PKCE, code exchange, user and emails);
  identity service (find, link, unlink, sign in); shared sign-up gate in `onboarding.py`.
- [x] 3. `nimbora.api.github_signin` routes. Integration tests
  (`tests/integration/test_github_signin.py`, 7 tests): new account and repeat sign-in,
  login rename, state single use and purpose binding, no automatic linking, explicit link and
  unlink, link conflicts and session binding, API tokens refused, closed sign-up, invitations,
  unverified email, disabled users, not configured.
- [x] 4. Simulated GitHub: authorize page, single-use codes, PKCE and `redirect_uri` checks,
  `/user`, `/user/emails`.
- [x] 5. Web: "Continue with GitHub" on sign-in and sign-up, state cookie, callback route,
  Settings "Sign-in methods" (link, unlink, GitHub-only accounts). Unit tests for the cookie
  and outcome mapping.
- [x] 6. Docs: GitHub App guide (second callback URL, email permission, checklist items 8–10),
  API contracts, data model, threat model, configuration reference, roadmap.

## Verification notes

- Browser walkthrough against the simulated GitHub: 10/10 (sign-up with GitHub, GitHub-only
  settings, sign back in, a copied callback refused in another browser, no automatic linking,
  link, sign in through the link, unlink).
- The walkthrough found that the unlink confirmation vanished with its form; unlinking now
  redirects to Settings with the message.
- Not verified against github.com (same status as 3a); see the guide's checklist.
