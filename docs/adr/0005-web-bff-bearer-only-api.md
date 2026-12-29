# ADR-0005: Web app as backend-for-frontend; the API accepts bearer tokens only

- Status: accepted (Phase 2)

## Context

The browser needs a session. The CLI and automation need tokens. If the API accepted cookies,
every state-changing endpoint would need CSRF protection, and the API would have to be exposed
to browsers (CORS, cookie domain decisions).

## Decision

- The API authenticates only `Authorization: Bearer` tokens: session tokens (`nbs_`) and API
  tokens (`nbt_`). It never reads cookies.
- The Next.js server is a backend-for-frontend. On sign-in it receives the session token and
  stores it in an `HttpOnly`, `SameSite=Lax`, `Secure` (`__Host-`-prefixed) cookie on the web
  origin. Server components and server actions forward it to the API.
- Browser JavaScript never sees the token. The browser never calls the API directly.
- CSRF protection for the web tier comes from Next.js server actions (POST only, Origin must
  match Host) plus `SameSite=Lax` cookies.
- The web forwards `User-Agent` and `X-Forwarded-For`. The API trusts `X-Forwarded-For` only
  from `FORWARDED_ALLOW_IPS` (the web tier).

## Consequences

- One authentication mechanism in the API, with no CSRF surface there.
- The API can stay on a private network; only the web needs to be public (CLI users may still
  reach the API through a reverse proxy).
- Every page render makes server-to-server API calls; latency between web and API matters.
