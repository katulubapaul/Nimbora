from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Depends, Response, status

from nimbora.core.deps import DbSession, Limiter, Meta
from nimbora.core.runtime import Runtime, get_runtime
from nimbora.modules.identity import service
from nimbora.modules.identity.deps import SessionPrincipal
from nimbora.modules.identity.schemas import (
    LoginIn,
    PasswordChangeIn,
    ProfileUpdateIn,
    SessionOut,
    UserOut,
)

router = APIRouter(tags=["auth"])

LOGIN_PER_EMAIL = 10
LOGIN_PER_IP = 50
LOGIN_WINDOW_SECONDS = 15 * 60


@router.post("/auth/login", response_model=SessionOut, summary="Sign in with email and password")
async def login(
    body: LoginIn,
    db: DbSession,
    meta: Meta,
    limiter: Limiter,
    runtime: Annotated[Runtime, Depends(get_runtime)],
) -> SessionOut:
    await limiter.hit(
        "login-ip", meta.ip or "unknown", limit=LOGIN_PER_IP, window_seconds=LOGIN_WINDOW_SECONDS
    )
    await limiter.hit(
        "login-email",
        service.normalize_email(body.email),
        limit=LOGIN_PER_EMAIL,
        window_seconds=LOGIN_WINDOW_SECONDS,
    )
    token, session, user = await service.login(
        db, email=body.email, password=body.password, meta=meta, settings=runtime.settings
    )
    await db.commit()
    return SessionOut(token=token, expires_at=session.expires_at, user=UserOut.model_validate(user))


@router.post(
    "/auth/logout", status_code=status.HTTP_204_NO_CONTENT, summary="Revoke the current session"
)
async def logout(principal: SessionPrincipal, db: DbSession, meta: Meta) -> Response:
    await service.revoke_session(db, principal=principal, meta=meta)
    await db.commit()
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.get("/me", response_model=UserOut, tags=["account"], summary="Current user")
async def me(principal: SessionPrincipal, db: DbSession) -> UserOut:
    return UserOut.model_validate(await service.get_user(db, principal.user_id))


@router.patch("/me", response_model=UserOut, tags=["account"], summary="Update profile")
async def update_me(
    body: ProfileUpdateIn, principal: SessionPrincipal, db: DbSession, meta: Meta
) -> UserOut:
    user = await service.update_profile(
        db, principal=principal, display_name=body.display_name, ui_mode=body.ui_mode, meta=meta
    )
    await db.commit()
    return UserOut.model_validate(user)


@router.post(
    "/me/password",
    status_code=status.HTTP_204_NO_CONTENT,
    tags=["account"],
    summary="Change password and sign out other sessions",
)
async def change_password(
    body: PasswordChangeIn,
    principal: SessionPrincipal,
    db: DbSession,
    meta: Meta,
    limiter: Limiter,
) -> Response:
    await limiter.hit(
        "password-change", str(principal.user_id), limit=LOGIN_PER_EMAIL,
        window_seconds=LOGIN_WINDOW_SECONDS,
    )  # fmt: skip
    await service.change_password(
        db,
        principal=principal,
        current_password=body.current_password,
        new_password=body.new_password,
        meta=meta,
    )
    await db.commit()
    return Response(status_code=status.HTTP_204_NO_CONTENT)
