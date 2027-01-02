"""Organizations, memberships, invitations, and org-scoped API token management.

Every function that touches tenant data filters by ``org_id`` explicitly. Row-level security on
some tables is a second line of defense, not a replacement.
"""

from __future__ import annotations

import uuid
from collections.abc import Iterable
from datetime import timedelta

from sqlalchemy import func, select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from nimbora.core import tokens
from nimbora.core.db import utcnow
from nimbora.core.deps import RequestMeta, set_tenant
from nimbora.core.errors import ConflictError, ForbiddenError, NotFoundError
from nimbora.core.pagination import Page, paginate
from nimbora.modules.audit import service as audit
from nimbora.modules.audit.schemas import Actor
from nimbora.modules.identity import service as identity
from nimbora.modules.identity.schemas import ApiTokenCreated, ApiTokenOut, Principal
from nimbora.modules.orgs.models import Invitation, Membership, Organization
from nimbora.modules.orgs.permissions import (
    ROLE_PERMISSIONS,
    ROLE_RANK,
    TOKEN_SCOPABLE,
    Permission,
    Role,
    effective_permissions,
)
from nimbora.modules.orgs.schemas import (
    InvitationCreated,
    InvitationOut,
    InvitationStatus,
    MemberOut,
    OrgContext,
    OrgOut,
)

INVITATION_TTL = timedelta(days=7)


def _org_out(org: Organization, role: Role, permissions: frozenset[Permission]) -> OrgOut:
    return OrgOut(
        id=org.id,
        slug=org.slug,
        name=org.name,
        role=role,
        permissions=sorted(permissions),
        ai_enabled=org.ai_enabled,
        ai_auto_approve=list(org.ai_auto_approve or []),
        created_at=org.created_at,
    )


def _scopes_for(principal: Principal) -> frozenset[str] | None:
    return principal.scopes if principal.kind == "api_token" else None


# --- organizations -----------------------------------------------------------------------


async def create_org(
    db: AsyncSession, *, principal: Principal, slug: str, name: str, meta: RequestMeta
) -> OrgOut:
    org = Organization(slug=slug, name=name)
    db.add(org)
    try:
        await db.flush()
    except IntegrityError as exc:
        await db.rollback()
        raise ConflictError("An organization with this slug already exists.") from exc
    db.add(Membership(org_id=org.id, user_id=principal.user_id, role=Role.OWNER))
    await set_tenant(db, org.id)
    audit.record(
        db, meta=meta, actor=principal.actor(), action="org.create", org_id=org.id,
        target_type="organization", target_id=org.id, metadata={"slug": slug},
    )  # fmt: skip
    return _org_out(org, Role.OWNER, effective_permissions(Role.OWNER, None))


async def list_orgs(db: AsyncSession, *, principal: Principal) -> list[OrgOut]:
    stmt = (
        select(Organization, Membership.role)
        .join(Membership, Membership.org_id == Organization.id)
        .where(Membership.user_id == principal.user_id)
        .order_by(Organization.name, Organization.id)
    )
    if principal.token_org_id is not None:
        stmt = stmt.where(Organization.id == principal.token_org_id)
    rows = (await db.execute(stmt)).all()
    scopes = _scopes_for(principal)
    return [
        _org_out(org, Role(role), effective_permissions(Role(role), scopes)) for org, role in rows
    ]


async def resolve_context(
    db: AsyncSession, *, slug: str, principal: Principal
) -> OrgContext | None:
    """Return the caller's context in the org, or None if the org is unknown or off-limits."""
    row = (
        await db.execute(
            select(Organization, Membership.role)
            .join(Membership, Membership.org_id == Organization.id)
            .where(Organization.slug == slug.lower(), Membership.user_id == principal.user_id)
        )
    ).one_or_none()
    if row is None:
        return None
    org, role_value = row
    if principal.token_org_id is not None and principal.token_org_id != org.id:
        return None
    role = Role(role_value)
    return OrgContext(
        org_id=org.id,
        org_slug=org.slug,
        org_name=org.name,
        role=role,
        permissions=effective_permissions(role, _scopes_for(principal)),
        principal=principal,
    )


async def context_for_user(
    db: AsyncSession, org_id: uuid.UUID, *, principal: Principal, allowed: frozenset[str]
) -> OrgContext | None:
    """A context for work done on someone's behalf outside a request (the assistant's tools):
    their current role's permissions, narrowed to ``allowed`` (what they had when they asked).
    None if they are no longer a member."""
    row = (
        await db.execute(
            select(Organization, Membership.role)
            .join(Membership, Membership.org_id == Organization.id)
            .where(Organization.id == org_id, Membership.user_id == principal.user_id)
        )
    ).one_or_none()
    if row is None:
        return None
    org, role_value = row
    role = Role(role_value)
    return OrgContext(
        org_id=org.id, org_slug=org.slug, org_name=org.name, role=role,
        permissions=frozenset(p for p in ROLE_PERMISSIONS[role] if p.value in allowed),
        principal=principal,
    )  # fmt: skip


async def all_org_ids(db: AsyncSession) -> list[uuid.UUID]:
    """Every organization (for system jobs that then work tenant by tenant under RLS)."""
    return list((await db.execute(select(Organization.id).order_by(Organization.id))).scalars())


async def org_slug_by_id(db: AsyncSession, org_id: uuid.UUID) -> str | None:
    result = await db.execute(select(Organization.slug).where(Organization.id == org_id))
    return result.scalar_one_or_none()


def org_out_for(ctx: OrgContext, org: Organization) -> OrgOut:
    return _org_out(org, ctx.role, ctx.permissions)


async def get_org(db: AsyncSession, ctx: OrgContext) -> OrgOut:
    org = await db.get(Organization, ctx.org_id)
    if org is None:  # pragma: no cover - ctx was just resolved
        raise NotFoundError("Organization not found.")
    return org_out_for(ctx, org)


async def update_org(
    db: AsyncSession, ctx: OrgContext, *, name: str | None, meta: RequestMeta,
    ai_enabled: bool | None = None, ai_auto_approve: list[str] | None = None,
) -> OrgOut:  # fmt: skip
    org = await db.get(Organization, ctx.org_id)
    if org is None:  # pragma: no cover
        raise NotFoundError("Organization not found.")
    changed: dict[str, object] = {}
    if name is not None and name != org.name:
        org.name, changed["name"] = name, True
    if ai_enabled is not None and ai_enabled != org.ai_enabled:
        org.ai_enabled, changed["ai_enabled"] = ai_enabled, ai_enabled
    if ai_auto_approve is not None:
        kinds = sorted(set(ai_auto_approve))
        if kinds != sorted(org.ai_auto_approve or []):
            org.ai_auto_approve, changed["ai_auto_approve"] = kinds, kinds
    if changed:
        audit.record(
            db, meta=meta, actor=ctx.principal.actor(), action="org.update", org_id=ctx.org_id,
            target_type="organization", target_id=ctx.org_id,
            metadata={"fields": sorted(changed), "ai_enabled": changed.get("ai_enabled"),
                      "ai_auto_approve": changed.get("ai_auto_approve")},
        )  # fmt: skip
    return org_out_for(ctx, org)


async def ai_auto_approve(db: AsyncSession, org_id: uuid.UUID) -> frozenset[str]:
    """Proposal kinds the organization lets the assistant apply without approval."""
    org = await db.get(Organization, org_id)
    return frozenset(org.ai_auto_approve or []) if org else frozenset()


async def ai_enabled(db: AsyncSession, org_id: uuid.UUID) -> bool:
    org = await db.get(Organization, org_id)
    return bool(org and org.ai_enabled)


# --- members -----------------------------------------------------------------------------


async def lock_org(db: AsyncSession, org_id: uuid.UUID) -> None:
    """Serialize membership changes in one org so the last-owner check cannot race."""
    await db.execute(select(Organization.id).where(Organization.id == org_id).with_for_update())


async def _owner_count(db: AsyncSession, org_id: uuid.UUID) -> int:
    stmt = select(func.count()).where(Membership.org_id == org_id, Membership.role == Role.OWNER)
    return int((await db.execute(stmt)).scalar_one())


async def count_approvers(
    db: AsyncSession, org_id: uuid.UUID, *, excluding: uuid.UUID | None
) -> int:
    """Members whose role can approve sensitive changes (admins and owners)."""
    stmt = (
        select(func.count())
        .select_from(Membership)
        .where(Membership.org_id == org_id, Membership.role.in_(("admin", "owner")))
    )
    if excluding is not None:
        stmt = stmt.where(Membership.user_id != excluding)
    return int((await db.execute(stmt)).scalar_one())


async def _get_membership(db: AsyncSession, org_id: uuid.UUID, user_id: uuid.UUID) -> Membership:
    m = (
        await db.execute(
            select(Membership).where(Membership.org_id == org_id, Membership.user_id == user_id)
        )
    ).scalar_one_or_none()
    if m is None:
        raise NotFoundError("Member not found.")
    return m


async def list_members(
    db: AsyncSession, ctx: OrgContext, *, limit: int, cursor: uuid.UUID | None
) -> Page[MemberOut]:
    stmt = select(Membership).where(Membership.org_id == ctx.org_id)
    rows, next_cursor = await paginate(db, stmt, Membership.id, limit=limit, cursor=cursor)
    users = await identity.get_user_summaries(db, (m.user_id for m in rows))
    items = [
        MemberOut(
            user_id=m.user_id,
            email=users[m.user_id].email,
            display_name=users[m.user_id].display_name,
            role=Role(m.role),
            joined_at=m.created_at,
        )
        for m in rows
        if m.user_id in users
    ]
    return Page[MemberOut](items=items, next_cursor=next_cursor)


async def member_contacts(
    db: AsyncSession, org_id: uuid.UUID, user_ids: Iterable[uuid.UUID]
) -> dict[uuid.UUID, tuple[str, str]]:
    """(email, display name) of those of ``user_ids`` who are members now."""
    wanted = set(user_ids)
    if not wanted:
        return {}
    members = (
        await db.execute(
            select(Membership.user_id).where(
                Membership.org_id == org_id, Membership.user_id.in_(wanted)
            )
        )
    ).scalars()
    users = await identity.get_user_summaries(db, members)
    return {uid: (u.email, u.display_name) for uid, u in users.items()}


async def update_member_role(
    db: AsyncSession, ctx: OrgContext, *, user_id: uuid.UUID, role: Role, meta: RequestMeta
) -> MemberOut:
    await lock_org(db, ctx.org_id)
    membership = await _get_membership(db, ctx.org_id, user_id)
    current = Role(membership.role)
    if Role.OWNER in (current, role) and not ctx.can(Permission.OWNER_MANAGE):
        raise ForbiddenError("Only owners can grant or change the owner role.")
    if current == Role.OWNER and role != Role.OWNER and await _owner_count(db, ctx.org_id) <= 1:
        raise ConflictError("An organization must keep at least one owner.")
    if current != role:
        membership.role = role
        audit.record(
            db, meta=meta, actor=ctx.principal.actor(), action="member.role_change",
            org_id=ctx.org_id, target_type="user", target_id=user_id,
            metadata={"from": current.value, "to": role.value},
        )  # fmt: skip
    users = await identity.get_user_summaries(db, [user_id])
    return MemberOut(
        user_id=user_id,
        email=users[user_id].email,
        display_name=users[user_id].display_name,
        role=role,
        joined_at=membership.created_at,
    )


async def remove_member(
    db: AsyncSession, ctx: OrgContext, *, user_id: uuid.UUID, meta: RequestMeta
) -> None:
    is_self = user_id == ctx.principal.user_id
    if not is_self and not ctx.can(Permission.MEMBER_WRITE):
        raise ForbiddenError("You do not have permission to remove members.")
    await lock_org(db, ctx.org_id)
    membership = await _get_membership(db, ctx.org_id, user_id)
    if Role(membership.role) == Role.OWNER:
        if not is_self and not ctx.can(Permission.OWNER_MANAGE):
            raise ForbiddenError("Only owners can remove an owner.")
        if await _owner_count(db, ctx.org_id) <= 1:
            raise ConflictError("An organization must keep at least one owner.")
    await db.delete(membership)
    await identity.revoke_user_tokens_in_org(db, org_id=ctx.org_id, user_id=user_id)
    audit.record(
        db, meta=meta, actor=ctx.principal.actor(),
        action="member.leave" if is_self else "member.remove",
        org_id=ctx.org_id, target_type="user", target_id=user_id,
    )  # fmt: skip


# --- invitations -------------------------------------------------------------------------


def _invitation_status(inv: Invitation) -> InvitationStatus:
    if inv.accepted_at is not None:
        return "accepted"
    if inv.revoked_at is not None:
        return "revoked"
    if inv.expires_at <= utcnow():
        return "expired"
    return "pending"


def _invitation_out(inv: Invitation) -> InvitationOut:
    return InvitationOut(
        id=inv.id,
        email=inv.email,
        role=Role(inv.role),
        status=_invitation_status(inv),
        invited_by_user_id=inv.invited_by_user_id,
        created_at=inv.created_at,
        expires_at=inv.expires_at,
    )


async def create_invitation(
    db: AsyncSession, ctx: OrgContext, *, email: str, role: Role, meta: RequestMeta
) -> InvitationCreated:
    if ROLE_RANK[role] > ROLE_RANK[ctx.role]:
        raise ForbiddenError("You cannot invite someone with a higher role than your own.")
    if role == Role.OWNER and not ctx.can(Permission.OWNER_MANAGE):
        raise ForbiddenError("Only owners can invite owners.")
    email = identity.normalize_email(email)
    existing_user = await identity.find_user_by_email(db, email)
    if existing_user is not None:
        already = await db.execute(
            select(Membership.id).where(
                Membership.org_id == ctx.org_id, Membership.user_id == existing_user.id
            )
        )
        if already.scalar_one_or_none() is not None:
            raise ConflictError("This person is already a member.")
    now = utcnow()
    # Re-inviting replaces any pending invitation for the same email.
    await db.execute(
        update(Invitation)
        .where(
            Invitation.org_id == ctx.org_id,
            Invitation.email == email,
            Invitation.accepted_at.is_(None),
            Invitation.revoked_at.is_(None),
        )
        .values(revoked_at=now)
    )
    token = tokens.generate(tokens.INVITATION_PREFIX)
    invitation = Invitation(
        org_id=ctx.org_id,
        email=email,
        role=role,
        token_hash=tokens.hash_token(token),
        invited_by_user_id=ctx.principal.user_id,
        expires_at=now + INVITATION_TTL,
    )
    db.add(invitation)
    await db.flush()
    audit.record(
        db, meta=meta, actor=ctx.principal.actor(), action="invitation.create", org_id=ctx.org_id,
        target_type="invitation", target_id=invitation.id, metadata={"role": role.value},
    )  # fmt: skip
    return InvitationCreated(token=token, invitation=_invitation_out(invitation))


async def list_invitations(
    db: AsyncSession, ctx: OrgContext, *, limit: int, cursor: uuid.UUID | None
) -> Page[InvitationOut]:
    stmt = select(Invitation).where(Invitation.org_id == ctx.org_id)
    rows, next_cursor = await paginate(
        db, stmt, Invitation.id, limit=limit, cursor=cursor, newest_first=True
    )
    return Page[InvitationOut](items=[_invitation_out(i) for i in rows], next_cursor=next_cursor)


async def revoke_invitation(
    db: AsyncSession, ctx: OrgContext, *, invitation_id: uuid.UUID, meta: RequestMeta
) -> None:
    inv = (
        await db.execute(
            select(Invitation).where(
                Invitation.org_id == ctx.org_id, Invitation.id == invitation_id
            )
        )
    ).scalar_one_or_none()
    if inv is None:
        raise NotFoundError("Invitation not found.")
    if _invitation_status(inv) != "pending":
        raise ConflictError("Only pending invitations can be revoked.")
    inv.revoked_at = utcnow()
    audit.record(
        db, meta=meta, actor=ctx.principal.actor(), action="invitation.revoke", org_id=ctx.org_id,
        target_type="invitation", target_id=inv.id,
    )  # fmt: skip


async def find_pending_invitation(db: AsyncSession, *, token: str, email: str) -> Invitation | None:
    """A pending invitation matching both the token and the email, locked for acceptance."""
    if not token.startswith(tokens.INVITATION_PREFIX) or not tokens.is_well_formed(token):
        return None
    inv = (
        await db.execute(
            select(Invitation)
            .where(Invitation.token_hash == tokens.hash_token(token))
            .with_for_update()
        )
    ).scalar_one_or_none()
    if inv is None or _invitation_status(inv) != "pending":
        return None
    if inv.email != identity.normalize_email(email):
        return None
    return inv


async def accept_invitation(
    db: AsyncSession,
    *,
    invitation: Invitation,
    user_id: uuid.UUID,
    actor: Actor,
    meta: RequestMeta,
) -> OrgOut:
    org = await db.get(Organization, invitation.org_id)
    if org is None:  # pragma: no cover - FK cascade removes invitations with their org
        raise NotFoundError("Invitation not found.")
    existing = await db.execute(
        select(Membership.id).where(Membership.org_id == org.id, Membership.user_id == user_id)
    )
    if existing.scalar_one_or_none() is not None:
        raise ConflictError("You are already a member of this organization.")
    role = Role(invitation.role)
    db.add(Membership(org_id=org.id, user_id=user_id, role=role))
    invitation.accepted_at = utcnow()
    invitation.accepted_by_user_id = user_id
    await set_tenant(db, org.id)
    audit.record(
        db, meta=meta, actor=actor, action="invitation.accept", org_id=org.id,
        target_type="invitation", target_id=invitation.id, metadata={"role": role.value},
    )  # fmt: skip
    return _org_out(org, role, effective_permissions(role, None))


async def accept_invitation_by_token(
    db: AsyncSession, *, principal: Principal, token: str, meta: RequestMeta
) -> OrgOut:
    user = await identity.get_user(db, principal.user_id)
    invitation = await find_pending_invitation(db, token=token, email=user.email)
    if invitation is None:
        # Same response for unknown, expired, used, or someone else's invitation.
        raise NotFoundError("Invitation not found or no longer valid.")
    return await accept_invitation(
        db, invitation=invitation, user_id=user.id, actor=principal.actor(), meta=meta
    )


# --- API tokens --------------------------------------------------------------------------


async def create_api_token(
    db: AsyncSession,
    ctx: OrgContext,
    *,
    name: str,
    scopes: list[Permission],
    expires_in_days: int,
    meta: RequestMeta,
) -> ApiTokenCreated:
    if not ctx.principal.is_session:
        raise ForbiddenError("API tokens cannot create other API tokens.")
    requested = set(scopes)
    not_scopable = requested - TOKEN_SCOPABLE
    if not_scopable:
        raise ForbiddenError(
            "These permissions cannot be granted to API tokens: "
            + ", ".join(sorted(p.value for p in not_scopable))
        )
    beyond_role = requested - ctx.permissions
    if beyond_role:
        raise ForbiddenError(
            "A token cannot have permissions your role lacks: "
            + ", ".join(sorted(p.value for p in beyond_role))
        )
    return await identity.create_api_token(
        db,
        org_id=ctx.org_id,
        principal=ctx.principal,
        name=name,
        scopes=[p.value for p in requested],
        expires_in_days=expires_in_days,
        meta=meta,
    )


async def list_api_tokens(
    db: AsyncSession, ctx: OrgContext, *, limit: int, cursor: uuid.UUID | None
) -> Page[ApiTokenOut]:
    user_filter = None if ctx.can(Permission.TOKEN_ADMIN) else ctx.principal.user_id
    return await identity.list_api_tokens(
        db, org_id=ctx.org_id, user_id=user_filter, limit=limit, cursor=cursor
    )


async def revoke_api_token(
    db: AsyncSession, ctx: OrgContext, *, token_id: uuid.UUID, meta: RequestMeta
) -> None:
    owner_filter = None if ctx.can(Permission.TOKEN_ADMIN) else ctx.principal.user_id
    await identity.revoke_api_token(
        db,
        org_id=ctx.org_id,
        token_id=token_id,
        owner_user_id=owner_filter,
        principal=ctx.principal,
        meta=meta,
    )
