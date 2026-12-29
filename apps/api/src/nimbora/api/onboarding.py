"""Sign-up. Lives in the API layer because it combines identity (users) and orgs (invitations)."""

from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Depends, status
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from nimbora.core.config import Settings
from nimbora.core.deps import DbSession, Limiter, Meta
from nimbora.core.errors import ForbiddenError, NimboraError
from nimbora.core.runtime import Runtime, get_runtime
from nimbora.modules.audit.schemas import Actor
from nimbora.modules.identity import service as identity
from nimbora.modules.identity.schemas import SessionOut, SignupIn, UserOut
from nimbora.modules.orgs import service as orgs
from nimbora.modules.orgs.models import Invitation

router = APIRouter(tags=["auth"])

SIGNUP_PER_IP = 10
SIGNUP_WINDOW_SECONDS = 60 * 60
# Arbitrary constant key for pg_advisory_xact_lock: serializes sign-ups when sign-up is closed,
# so two simultaneous "first user" requests cannot both succeed.
_SIGNUP_LOCK_KEY = 0x4E494D42


class InvalidInvitationError(NimboraError):
    status_code = 400
    code = "invalid-invitation"
    title = "Invitation not valid"


class SignupClosedError(ForbiddenError):
    code = "signup-closed"
    title = "Sign-up is closed"


async def check_signup_allowed(
    db: AsyncSession, settings: Settings, *, invitation_token: str | None, email: str
) -> Invitation | None:
    """Shared by email and GitHub sign-up. Returns the invitation to accept, if any."""
    invitation = None
    if invitation_token:
        invitation = await orgs.find_pending_invitation(db, token=invitation_token, email=email)
        if invitation is None:
            raise InvalidInvitationError(
                "The invitation is invalid, expired, or was sent to a different email address."
            )
    if not settings.signup_enabled and invitation is None:
        await db.execute(text("SELECT pg_advisory_xact_lock(:k)"), {"k": _SIGNUP_LOCK_KEY})
        if await identity.count_users(db) > 0:
            raise SignupClosedError("Sign-up is disabled on this instance. Ask for an invitation.")
    return invitation


@router.post(
    "/auth/signup",
    response_model=SessionOut,
    status_code=status.HTTP_201_CREATED,
    summary="Create an account (optionally accepting an invitation)",
)
async def signup(
    body: SignupIn,
    db: DbSession,
    meta: Meta,
    limiter: Limiter,
    runtime: Annotated[Runtime, Depends(get_runtime)],
) -> SessionOut:
    settings = runtime.settings
    await limiter.hit(
        "signup-ip", meta.ip or "unknown", limit=SIGNUP_PER_IP, window_seconds=SIGNUP_WINDOW_SECONDS
    )

    invitation = await check_signup_allowed(
        db, settings, invitation_token=body.invitation_token, email=body.email
    )

    user = await identity.create_user(
        db, email=body.email, display_name=body.display_name, password=body.password, meta=meta
    )
    if invitation is not None:
        await orgs.accept_invitation(
            db,
            invitation=invitation,
            user_id=user.id,
            actor=Actor(type="user", id=user.id),
            meta=meta,
        )
    token, session = identity.create_session(db, user=user, meta=meta, settings=settings)
    await db.commit()
    return SessionOut(token=token, expires_at=session.expires_at, user=UserOut.model_validate(user))
