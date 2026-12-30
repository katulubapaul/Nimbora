"""Sign in with GitHub (Phase 3d).

Lives in the API layer because sign-up through GitHub combines identity (users, identities) and
orgs (invitations), like ``onboarding.py``. Existing accounts are never linked automatically.
"""

from __future__ import annotations

import hashlib
import json
import secrets
import uuid
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, Response, status
from pydantic import BaseModel, ValidationError
from redis.asyncio import Redis

from nimbora.api.onboarding import check_signup_allowed
from nimbora.core.deps import DbSession, Limiter, Meta, RequestMeta
from nimbora.core.errors import ForbiddenError, NimboraError, ServiceUnavailableError
from nimbora.core.runtime import Runtime, get_runtime
from nimbora.modules.audit import service as audit
from nimbora.modules.audit.schemas import ANONYMOUS, Actor
from nimbora.modules.identity import service as identity
from nimbora.modules.identity.deps import SessionPrincipal
from nimbora.modules.identity.github_oauth import GitHubOAuth, GitHubSignInError, GitHubUser
from nimbora.modules.identity.schemas import (
    GitHubCallbackIn,
    GitHubSessionOut,
    GitHubStartIn,
    GitHubStartOut,
    IdentitiesOut,
    IdentityOut,
    ProvidersOut,
    UserOut,
)
from nimbora.modules.orgs import service as orgs

router = APIRouter(tags=["auth"])

PROVIDER = "github"
STATE_TTL_SECONDS = 600
GITHUB_PER_IP = 30
GITHUB_WINDOW_SECONDS = 15 * 60


class GitHubStateError(NimboraError):
    status_code = 400
    code = "github-state-invalid"
    title = "Sign-in link expired"


class GitHubEmailExistsError(NimboraError):
    status_code = 409
    code = "github-email-exists"
    title = "Account already exists"


class GitHubNoVerifiedEmailError(NimboraError):
    status_code = 400
    code = "github-no-verified-email"
    title = "No verified email"


class GitHubUpstreamError(NimboraError):
    status_code = 502
    code = "github-error"
    title = "GitHub error"


class AccountDisabledError(ForbiddenError):
    code = "account-disabled"
    title = "Account disabled"


class _State(BaseModel):
    purpose: Literal["signin", "link"]
    verifier: str
    user_id: uuid.UUID | None = None
    invitation_token: str | None = None


def _oauth(runtime: Runtime) -> GitHubOAuth:
    if not runtime.settings.github_signin_enabled:
        raise ServiceUnavailableError("Sign-in with GitHub is not configured on this instance.")
    return GitHubOAuth(runtime.settings)


def _key(state: str) -> str:
    return "gh-signin:" + hashlib.sha256(state.encode()).hexdigest()


async def _issue(redis: Redis, oauth: GitHubOAuth, data: _State) -> GitHubStartOut:
    state = secrets.token_urlsafe(32)
    await redis.set(_key(state), data.model_dump_json(), ex=STATE_TTL_SECONDS)
    return GitHubStartOut(
        authorize_url=oauth.authorize_url(state=state, verifier=data.verifier), state=state
    )


async def _consume(redis: Redis, state: str, purpose: str) -> _State:
    raw = await redis.getdel(_key(state))
    try:
        data = _State.model_validate(json.loads(raw)) if raw else None
    except (ValueError, ValidationError):
        data = None
    if data is None or data.purpose != purpose:
        raise GitHubStateError("This sign-in attempt expired or was already used. Start again.")
    return data


async def _github_user(oauth: GitHubOAuth, code: str, verifier: str) -> GitHubUser:
    try:
        token = await oauth.exchange_code(code, verifier)
        return await oauth.fetch_user(token)  # the token is discarded after this call
    except GitHubSignInError as exc:
        raise GitHubUpstreamError(str(exc)) from exc


async def _fail(db: DbSession, meta: RequestMeta, reason: str, user_id: uuid.UUID | None) -> None:
    audit.record(
        db, meta=meta, actor=ANONYMOUS, action="auth.login_failed", outcome="failure",
        target_type="user" if user_id else None, target_id=user_id,
        metadata={"method": PROVIDER, "reason": reason},
    )  # fmt: skip
    await db.commit()


@router.get("/auth/providers", response_model=ProvidersOut, summary="Available sign-in methods")
async def providers(runtime: Annotated[Runtime, Depends(get_runtime)]) -> ProvidersOut:
    return ProvidersOut(github=runtime.settings.github_signin_enabled)


@router.post("/auth/github/start", response_model=GitHubStartOut, summary="Start GitHub sign-in")
async def start_signin(
    body: GitHubStartIn,
    meta: Meta,
    limiter: Limiter,
    runtime: Annotated[Runtime, Depends(get_runtime)],
) -> GitHubStartOut:
    oauth = _oauth(runtime)
    await limiter.hit(
        "github-ip", meta.ip or "unknown", limit=GITHUB_PER_IP, window_seconds=GITHUB_WINDOW_SECONDS
    )
    data = _State(
        purpose="signin",
        verifier=secrets.token_urlsafe(48),
        invitation_token=body.invitation_token,
    )
    return await _issue(runtime.redis, oauth, data)


@router.post(
    "/auth/github/callback",
    response_model=GitHubSessionOut,
    summary="Finish GitHub sign-in (creates the account if new)",
)
async def finish_signin(
    body: GitHubCallbackIn,
    db: DbSession,
    meta: Meta,
    limiter: Limiter,
    runtime: Annotated[Runtime, Depends(get_runtime)],
) -> GitHubSessionOut:
    oauth = _oauth(runtime)
    await limiter.hit(
        "github-ip", meta.ip or "unknown", limit=GITHUB_PER_IP, window_seconds=GITHUB_WINDOW_SECONDS
    )
    data = await _consume(runtime.redis, body.state, "signin")
    gh = await _github_user(oauth, body.code, data.verifier)
    settings = runtime.settings

    found = await identity.find_identity(db, provider=PROVIDER, subject=str(gh.id))
    if found is not None:
        linked, user = found
        if user.is_disabled:
            await _fail(db, meta, "disabled", user.id)
            raise AccountDisabledError("This account is disabled.")
        linked.login = gh.login  # GitHub logins can change; the subject (user ID) does not
        token, session = identity.sign_in_with_identity(
            db, identity=linked, user=user, meta=meta, settings=settings
        )
        await db.commit()
        return GitHubSessionOut(
            token=token, expires_at=session.expires_at, user=UserOut.model_validate(user),
            created=False,
        )  # fmt: skip

    if gh.verified_primary_email is None:
        await _fail(db, meta, "no_verified_email", None)
        raise GitHubNoVerifiedEmailError(
            "Your GitHub account has no verified primary email. Verify it on GitHub and try again."
        )
    email = identity.normalize_email(gh.verified_primary_email)
    existing = await identity.find_user_by_email(db, email)
    if existing is not None:
        await _fail(db, meta, "email_exists", existing.id)
        raise GitHubEmailExistsError(
            "A Nimbora account already uses this email. Sign in with your password, then link "
            "GitHub in Settings."
        )
    invitation = await check_signup_allowed(
        db, settings, invitation_token=data.invitation_token, email=email
    )
    user = await identity.create_user(
        db, email=email, display_name=gh.name or gh.login, password=None, meta=meta,
        method=PROVIDER,
    )  # fmt: skip
    actor = Actor(type="user", id=user.id)
    linked = await identity.link_identity(
        db, user=user, provider=PROVIDER, subject=str(gh.id), login=gh.login, actor=actor,
        meta=meta,
    )  # fmt: skip
    if invitation is not None:
        await orgs.accept_invitation(
            db, invitation=invitation, user_id=user.id, actor=actor, meta=meta
        )
    token, session = identity.sign_in_with_identity(
        db, identity=linked, user=user, meta=meta, settings=settings
    )
    await db.commit()
    return GitHubSessionOut(
        token=token, expires_at=session.expires_at, user=UserOut.model_validate(user),
        created=True,
    )  # fmt: skip


@router.get(
    "/me/identities", response_model=IdentitiesOut, tags=["account"], summary="Sign-in methods"
)
async def my_identities(principal: SessionPrincipal, db: DbSession) -> IdentitiesOut:
    user = await identity.get_user(db, principal.user_id)
    rows = await identity.list_identities(db, user.id)
    return IdentitiesOut(
        has_password=user.password_hash is not None,
        identities=[IdentityOut.model_validate(r) for r in rows],
    )


@router.post(
    "/me/identities/github/start",
    response_model=GitHubStartOut,
    tags=["account"],
    summary="Start linking a GitHub account",
)
async def start_link(
    principal: SessionPrincipal,
    meta: Meta,
    limiter: Limiter,
    runtime: Annotated[Runtime, Depends(get_runtime)],
) -> GitHubStartOut:
    oauth = _oauth(runtime)
    await limiter.hit(
        "github-ip", meta.ip or "unknown", limit=GITHUB_PER_IP, window_seconds=GITHUB_WINDOW_SECONDS
    )
    data = _State(purpose="link", verifier=secrets.token_urlsafe(48), user_id=principal.user_id)
    return await _issue(runtime.redis, oauth, data)


@router.post(
    "/me/identities/github",
    response_model=IdentityOut,
    tags=["account"],
    summary="Finish linking a GitHub account",
)
async def finish_link(
    body: GitHubCallbackIn,
    principal: SessionPrincipal,
    db: DbSession,
    meta: Meta,
    limiter: Limiter,
    runtime: Annotated[Runtime, Depends(get_runtime)],
) -> IdentityOut:
    oauth = _oauth(runtime)
    await limiter.hit(
        "github-ip", meta.ip or "unknown", limit=GITHUB_PER_IP, window_seconds=GITHUB_WINDOW_SECONDS
    )
    data = await _consume(runtime.redis, body.state, "link")
    if data.user_id != principal.user_id:
        # Started by a different user: the state was issued to someone else's session.
        raise GitHubStateError("This link attempt was started by a different account. Start again.")
    gh = await _github_user(oauth, body.code, data.verifier)
    user = await identity.get_user(db, principal.user_id)
    linked = await identity.link_identity(
        db, user=user, provider=PROVIDER, subject=str(gh.id), login=gh.login,
        actor=principal.actor(), meta=meta,
    )  # fmt: skip
    await db.commit()
    return IdentityOut.model_validate(linked)


@router.delete(
    "/me/identities/github",
    status_code=status.HTTP_204_NO_CONTENT,
    tags=["account"],
    summary="Unlink GitHub (only for accounts with a password)",
)
async def unlink(principal: SessionPrincipal, db: DbSession, meta: Meta) -> Response:
    await identity.unlink_identity(db, principal=principal, provider=PROVIDER, meta=meta)
    await db.commit()
    return Response(status_code=status.HTTP_204_NO_CONTENT)
