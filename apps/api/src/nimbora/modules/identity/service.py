"""Users, sessions, and API tokens."""

from __future__ import annotations

import uuid
from collections.abc import Iterable
from datetime import datetime, timedelta

from sqlalchemy import func, select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from nimbora.core import tokens
from nimbora.core.config import Settings
from nimbora.core.db import utcnow
from nimbora.core.deps import RequestMeta
from nimbora.core.errors import ConflictError, NimboraError, NotFoundError, UnauthorizedError
from nimbora.core.pagination import Page, paginate
from nimbora.modules.audit import service as audit
from nimbora.modules.audit.schemas import ANONYMOUS, Actor
from nimbora.modules.identity import passwords
from nimbora.modules.identity.models import ApiToken, User, UserIdentity, UserSession
from nimbora.modules.identity.schemas import ApiTokenCreated, ApiTokenOut, Principal, UserSummary

_TOUCH_INTERVAL = timedelta(minutes=5)


class PasswordPolicyError(NimboraError):
    status_code = 422
    code = "validation-error"
    title = "Password does not meet requirements"


def normalize_email(email: str) -> str:
    return email.strip().lower()


# --- users -------------------------------------------------------------------------------


async def count_users(db: AsyncSession) -> int:
    return int((await db.execute(select(func.count()).select_from(User))).scalar_one())


async def get_user(db: AsyncSession, user_id: uuid.UUID) -> User:
    user = await db.get(User, user_id)
    if user is None:
        raise NotFoundError("User not found.")
    return user


async def find_user_by_email(db: AsyncSession, email: str) -> User | None:
    result = await db.execute(select(User).where(User.email == normalize_email(email)))
    return result.scalar_one_or_none()


async def get_user_summaries(
    db: AsyncSession, user_ids: Iterable[uuid.UUID]
) -> dict[uuid.UUID, UserSummary]:
    ids = list(set(user_ids))
    if not ids:
        return {}
    rows = (await db.execute(select(User).where(User.id.in_(ids)))).scalars().all()
    return {u.id: UserSummary(id=u.id, email=u.email, display_name=u.display_name) for u in rows}


async def create_user(
    db: AsyncSession,
    *,
    email: str,
    display_name: str,
    password: str | None,
    meta: RequestMeta,
    method: str = "password",
) -> User:
    """``password=None`` creates an account that signs in only through a linked identity."""
    email = normalize_email(email)
    if password is not None and (reason := passwords.policy_violation(password, email=email)):
        raise PasswordPolicyError(reason)
    user = User(
        email=email,
        display_name=display_name,
        password_hash=await passwords.hash_password(password) if password is not None else None,
    )
    db.add(user)
    try:
        await db.flush()
    except IntegrityError as exc:
        await db.rollback()
        raise ConflictError("An account with this email already exists.") from exc
    audit.record(
        db,
        meta=meta,
        actor=Actor(type="user", id=user.id),
        action="auth.signup",
        target_type="user",
        target_id=user.id,
        metadata={"method": method},
    )
    return user


async def authenticate(db: AsyncSession, *, email: str, password: str) -> User | None:
    """Return the user for valid credentials. Unknown emails cost the same time as bad passwords."""
    user = await find_user_by_email(db, email)
    if user is None or user.password_hash is None:
        await passwords.burn_verification_time(password)
        return None
    if not await passwords.verify_password(user.password_hash, password):
        return None
    if user.is_disabled:
        return None
    if passwords.needs_rehash(user.password_hash):
        user.password_hash = await passwords.hash_password(password)
    return user


async def login(
    db: AsyncSession, *, email: str, password: str, meta: RequestMeta, settings: Settings
) -> tuple[str, UserSession, User]:
    user = await authenticate(db, email=email, password=password)
    if user is None:
        existing = await find_user_by_email(db, email)
        audit.record(
            db,
            meta=meta,
            actor=ANONYMOUS,
            action="auth.login_failed",
            outcome="failure",
            target_type="user" if existing else None,
            target_id=existing.id if existing else None,
        )
        await db.commit()
        raise UnauthorizedError("Invalid email or password.")
    token, session = create_session(db, user=user, meta=meta, settings=settings)
    audit.record(
        db, meta=meta, actor=Actor(type="user", id=user.id), action="auth.login",
        target_type="user", target_id=user.id,
    )  # fmt: skip
    return token, session, user


async def update_profile(
    db: AsyncSession,
    *,
    principal: Principal,
    display_name: str | None,
    ui_mode: str | None,
    meta: RequestMeta,
) -> User:
    user = await get_user(db, principal.user_id)
    changed: list[str] = []
    if display_name is not None and display_name != user.display_name:
        user.display_name = display_name
        changed.append("display_name")
    if ui_mode is not None and ui_mode != user.ui_mode:
        user.ui_mode = ui_mode
        changed.append("ui_mode")
    if changed:
        audit.record(
            db, meta=meta, actor=principal.actor(), action="user.update",
            target_type="user", target_id=user.id, metadata={"fields": changed},
        )  # fmt: skip
    return user


async def change_password(
    db: AsyncSession,
    *,
    principal: Principal,
    current_password: str,
    new_password: str,
    meta: RequestMeta,
) -> None:
    user = await get_user(db, principal.user_id)
    if user.password_hash is None or not await passwords.verify_password(
        user.password_hash, current_password
    ):
        raise UnauthorizedError("Current password is incorrect.")
    if reason := passwords.policy_violation(new_password, email=user.email):
        raise PasswordPolicyError(reason)
    user.password_hash = await passwords.hash_password(new_password)
    # Revoke every other session: whoever knew the old password must not stay signed in.
    await db.execute(
        update(UserSession)
        .where(
            UserSession.user_id == user.id,
            UserSession.id != principal.credential_id,
            UserSession.revoked_at.is_(None),
        )
        .values(revoked_at=utcnow())
    )
    audit.record(
        db, meta=meta, actor=principal.actor(), action="user.password_change",
        target_type="user", target_id=user.id,
    )  # fmt: skip


async def operator_reset_password(
    db: AsyncSession, *, email: str, new_password: str, revoke_tokens: bool
) -> tuple[int, int]:
    """Set a user's password from the instance's shell (no email delivery yet, so this is how
    a locked-out user gets back in). Signs them out everywhere; optionally revokes their API
    tokens too (for a compromised account). Returns (sessions, tokens) revoked. The caller
    commits."""
    user = await find_user_by_email(db, email)
    if user is None:
        raise NotFoundError("No user with that email address.")
    if reason := passwords.policy_violation(new_password, email=user.email):
        raise PasswordPolicyError(reason)
    user.password_hash = await passwords.hash_password(new_password)
    now = utcnow()
    sessions = await db.execute(
        update(UserSession)
        .where(UserSession.user_id == user.id, UserSession.revoked_at.is_(None))
        .values(revoked_at=now)
    )
    tokens = 0
    if revoke_tokens:
        result = await db.execute(
            update(ApiToken)
            .where(ApiToken.user_id == user.id, ApiToken.revoked_at.is_(None))
            .values(revoked_at=now)
        )
        tokens = int(result.rowcount or 0)  # type: ignore[attr-defined]
    audit.record(
        db, meta=RequestMeta(request_id=None, ip=None, user_agent=None),
        actor=Actor(type="system"), action="user.password_reset", target_type="user",
        target_id=user.id,
        metadata={"via": "operator", "sessions_revoked": int(sessions.rowcount or 0),  # type: ignore[attr-defined]
                  "tokens_revoked": tokens},
    )  # fmt: skip
    return int(sessions.rowcount or 0), tokens  # type: ignore[attr-defined]


# --- external identities (GitHub sign-in, Phase 3d) --------------------------------------


class IdentityConflictError(NimboraError):
    status_code = 409
    code = "identity-conflict"
    title = "Already linked"


async def find_identity(
    db: AsyncSession, *, provider: str, subject: str
) -> tuple[UserIdentity, User] | None:
    row = (
        await db.execute(
            select(UserIdentity, User)
            .join(User, User.id == UserIdentity.user_id)
            .where(UserIdentity.provider == provider, UserIdentity.subject == subject)
        )
    ).one_or_none()
    return (row[0], row[1]) if row else None


async def link_identity(
    db: AsyncSession,
    *,
    user: User,
    provider: str,
    subject: str,
    login: str,
    actor: Actor,
    meta: RequestMeta,
) -> UserIdentity:
    """Raises IdentityConflictError if the account or the user is already linked."""
    if await find_identity(db, provider=provider, subject=subject) is not None:
        raise IdentityConflictError("This GitHub account is already linked to a Nimbora account.")
    existing = (
        await db.execute(
            select(UserIdentity).where(
                UserIdentity.user_id == user.id, UserIdentity.provider == provider
            )
        )
    ).scalar_one_or_none()
    if existing is not None:
        raise IdentityConflictError(
            "Your account is already linked to a GitHub account. Unlink it first."
        )
    identity = UserIdentity(user_id=user.id, provider=provider, subject=subject, login=login)
    db.add(identity)
    try:
        await db.flush()
    except IntegrityError as exc:  # concurrent link
        await db.rollback()
        raise IdentityConflictError("This GitHub account is already linked.") from exc
    audit.record(
        db, meta=meta, actor=actor, action="user.identity_link", target_type="user",
        target_id=user.id, metadata={"provider": provider, "login": login},
    )  # fmt: skip
    return identity


async def list_identities(db: AsyncSession, user_id: uuid.UUID) -> list[UserIdentity]:
    rows = await db.execute(
        select(UserIdentity).where(UserIdentity.user_id == user_id).order_by(UserIdentity.id)
    )
    return list(rows.scalars().all())


async def unlink_identity(
    db: AsyncSession, *, principal: Principal, provider: str, meta: RequestMeta
) -> None:
    user = await get_user(db, principal.user_id)
    identity = (
        await db.execute(
            select(UserIdentity).where(
                UserIdentity.user_id == user.id, UserIdentity.provider == provider
            )
        )
    ).scalar_one_or_none()
    if identity is None:
        raise NotFoundError("No GitHub account is linked.")
    if user.password_hash is None:
        raise ConflictError(
            "This account has no password, so GitHub is its only way to sign in. "
            "It cannot be unlinked."
        )
    await db.delete(identity)
    audit.record(
        db, meta=meta, actor=principal.actor(), action="user.identity_unlink",
        target_type="user", target_id=user.id,
        metadata={"provider": provider, "login": identity.login},
    )  # fmt: skip


def sign_in_with_identity(
    db: AsyncSession, *, identity: UserIdentity, user: User, meta: RequestMeta, settings: Settings
) -> tuple[str, UserSession]:
    identity.last_login_at = utcnow()
    token, session = create_session(db, user=user, meta=meta, settings=settings)
    audit.record(
        db, meta=meta, actor=Actor(type="user", id=user.id), action="auth.login",
        target_type="user", target_id=user.id, metadata={"method": identity.provider},
    )  # fmt: skip
    return token, session


# --- sessions ----------------------------------------------------------------------------


def create_session(
    db: AsyncSession, *, user: User, meta: RequestMeta, settings: Settings
) -> tuple[str, UserSession]:
    token = tokens.generate(tokens.PREFIXES["session"])
    now = utcnow()
    session = UserSession(
        user_id=user.id,
        token_hash=tokens.hash_token(token),
        expires_at=now + timedelta(days=settings.session_absolute_days),
        last_seen_at=now,
        ip=meta.ip,
        user_agent=meta.user_agent,
    )
    db.add(session)
    return token, session


async def revoke_session(db: AsyncSession, *, principal: Principal, meta: RequestMeta) -> None:
    await db.execute(
        update(UserSession)
        .where(UserSession.id == principal.credential_id, UserSession.revoked_at.is_(None))
        .values(revoked_at=utcnow())
    )
    audit.record(
        db, meta=meta, actor=principal.actor(), action="auth.logout",
        target_type="user", target_id=principal.user_id,
    )  # fmt: skip


async def resolve_principal(db: AsyncSession, token: str, settings: Settings) -> Principal | None:
    """Map a bearer token to a principal, or None if it is invalid, expired, or revoked."""
    kind = tokens.kind_of(token)
    if kind is None:
        return None
    token_hash = tokens.hash_token(token)
    now = utcnow()
    if kind == "session":
        return await _resolve_session(db, token_hash, now, settings)
    return await _resolve_api_token(db, token_hash, now)


async def _resolve_session(
    db: AsyncSession, token_hash: bytes, now: datetime, settings: Settings
) -> Principal | None:
    row = (
        await db.execute(
            select(UserSession, User)
            .join(User, User.id == UserSession.user_id)
            .where(UserSession.token_hash == token_hash)
        )
    ).one_or_none()
    if row is None:
        return None
    session, user = row
    idle_deadline = session.last_seen_at + timedelta(days=settings.session_idle_days)
    if session.revoked_at is not None or user.is_disabled:
        return None
    if session.expires_at <= now or idle_deadline <= now:
        return None
    if now - session.last_seen_at > _TOUCH_INTERVAL:
        session.last_seen_at = now
        await db.commit()
    return Principal(kind="session", user_id=user.id, credential_id=session.id)


async def _resolve_api_token(
    db: AsyncSession, token_hash: bytes, now: datetime
) -> Principal | None:
    row = (
        await db.execute(
            select(ApiToken, User)
            .join(User, User.id == ApiToken.user_id)
            .where(ApiToken.token_hash == token_hash)
        )
    ).one_or_none()
    if row is None:
        return None
    api_token, user = row
    if api_token.revoked_at is not None or api_token.expires_at <= now or user.is_disabled:
        return None
    if api_token.last_used_at is None or now - api_token.last_used_at > _TOUCH_INTERVAL:
        api_token.last_used_at = now
        await db.commit()
    return Principal(
        kind="api_token",
        user_id=user.id,
        credential_id=api_token.id,
        token_org_id=api_token.org_id,
        scopes=frozenset(api_token.scopes),
    )


# --- API tokens (authorization is checked by the orgs module before calling these) --------


def _token_out(t: ApiToken) -> ApiTokenOut:
    return ApiTokenOut.model_validate(t)


async def create_api_token(
    db: AsyncSession,
    *,
    org_id: uuid.UUID,
    principal: Principal,
    name: str,
    scopes: list[str],
    expires_in_days: int,
    meta: RequestMeta,
) -> ApiTokenCreated:
    token = tokens.generate(tokens.PREFIXES["api_token"])
    api_token = ApiToken(
        org_id=org_id,
        user_id=principal.user_id,
        name=name,
        token_prefix=tokens.display_prefix(token),
        token_hash=tokens.hash_token(token),
        scopes=sorted(set(scopes)),
        expires_at=utcnow() + timedelta(days=expires_in_days),
    )
    db.add(api_token)
    await db.flush()
    audit.record(
        db, meta=meta, actor=principal.actor(), action="token.create", org_id=org_id,
        target_type="api_token", target_id=api_token.id,
        metadata={"name": name, "scopes": api_token.scopes, "expires_in_days": expires_in_days},
    )  # fmt: skip
    return ApiTokenCreated(token=token, api_token=_token_out(api_token))


async def list_api_tokens(
    db: AsyncSession,
    *,
    org_id: uuid.UUID,
    user_id: uuid.UUID | None,
    limit: int,
    cursor: uuid.UUID | None,
) -> Page[ApiTokenOut]:
    stmt = select(ApiToken).where(ApiToken.org_id == org_id)
    if user_id is not None:
        stmt = stmt.where(ApiToken.user_id == user_id)
    rows, next_cursor = await paginate(db, stmt, ApiToken.id, limit=limit, cursor=cursor)
    return Page[ApiTokenOut](items=[_token_out(t) for t in rows], next_cursor=next_cursor)


async def revoke_api_token(
    db: AsyncSession,
    *,
    org_id: uuid.UUID,
    token_id: uuid.UUID,
    owner_user_id: uuid.UUID | None,
    principal: Principal,
    meta: RequestMeta,
) -> None:
    """Revoke a token in ``org_id``. If ``owner_user_id`` is set, only that user's tokens match."""
    stmt = select(ApiToken).where(ApiToken.org_id == org_id, ApiToken.id == token_id)
    if owner_user_id is not None:
        stmt = stmt.where(ApiToken.user_id == owner_user_id)
    api_token = (await db.execute(stmt)).scalar_one_or_none()
    if api_token is None:
        raise NotFoundError("API token not found.")
    if api_token.revoked_at is None:
        api_token.revoked_at = utcnow()
        audit.record(
            db, meta=meta, actor=principal.actor(), action="token.revoke", org_id=org_id,
            target_type="api_token", target_id=api_token.id,
        )  # fmt: skip


async def revoke_user_tokens_in_org(
    db: AsyncSession, *, org_id: uuid.UUID, user_id: uuid.UUID
) -> None:
    await db.execute(
        update(ApiToken)
        .where(
            ApiToken.org_id == org_id, ApiToken.user_id == user_id, ApiToken.revoked_at.is_(None)
        )
        .values(revoked_at=utcnow())
    )
