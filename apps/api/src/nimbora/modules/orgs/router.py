from __future__ import annotations

import uuid

from fastapi import APIRouter, Response, status

from nimbora.core.deps import DbSession, Meta
from nimbora.core.pagination import DEFAULT_LIMIT, CursorParam, LimitParam, Page
from nimbora.modules.audit import service as audit
from nimbora.modules.audit.schemas import AuditEventOut
from nimbora.modules.identity.deps import CurrentPrincipal, SessionPrincipal
from nimbora.modules.identity.schemas import ApiTokenCreated, ApiTokenOut
from nimbora.modules.orgs import service
from nimbora.modules.orgs.deps import (
    AuditRead,
    MemberRead,
    MemberWrite,
    OrgRead,
    OrgWrite,
    TokenWrite,
)
from nimbora.modules.orgs.schemas import (
    ApiTokenCreateIn,
    InvitationAcceptIn,
    InvitationCreated,
    InvitationCreateIn,
    InvitationOut,
    MemberOut,
    MemberUpdateIn,
    OrgCreateIn,
    OrgOut,
    OrgUpdateIn,
)

router = APIRouter(tags=["organizations"])
ORG = "/orgs/{org_slug}"


@router.get("/orgs", response_model=list[OrgOut], summary="Organizations you belong to")
async def list_orgs(principal: CurrentPrincipal, db: DbSession) -> list[OrgOut]:
    return await service.list_orgs(db, principal=principal)


@router.post(
    "/orgs", response_model=OrgOut, status_code=status.HTTP_201_CREATED, summary="Create an org"
)
async def create_org(
    body: OrgCreateIn, principal: SessionPrincipal, db: DbSession, meta: Meta
) -> OrgOut:
    org = await service.create_org(
        db, principal=principal, slug=body.slug, name=body.name, meta=meta
    )
    await db.commit()
    return org


@router.get(ORG, response_model=OrgOut)
async def get_org(ctx: OrgRead, db: DbSession) -> OrgOut:
    return await service.get_org(db, ctx)


@router.patch(ORG, response_model=OrgOut)
async def update_org(
    body: OrgUpdateIn,
    ctx: OrgWrite,
    db: DbSession,
    meta: Meta,
) -> OrgOut:
    org = await service.update_org(
        db, ctx, name=body.name, ai_enabled=body.ai_enabled,
        ai_auto_approve=list(body.ai_auto_approve) if body.ai_auto_approve is not None else None,
        meta=meta,
    )  # fmt: skip
    await db.commit()
    return org


# --- members -----------------------------------------------------------------------------


@router.get(f"{ORG}/members", response_model=Page[MemberOut], tags=["members"])
async def list_members(
    ctx: MemberRead,
    db: DbSession,
    limit: LimitParam = DEFAULT_LIMIT,
    cursor: CursorParam = None,
) -> Page[MemberOut]:
    return await service.list_members(db, ctx, limit=limit, cursor=cursor)


@router.patch(f"{ORG}/members/{{user_id}}", response_model=MemberOut, tags=["members"])
async def update_member(
    user_id: uuid.UUID,
    body: MemberUpdateIn,
    ctx: MemberWrite,
    db: DbSession,
    meta: Meta,
) -> MemberOut:
    member = await service.update_member_role(db, ctx, user_id=user_id, role=body.role, meta=meta)
    await db.commit()
    return member


@router.delete(
    f"{ORG}/members/{{user_id}}",
    status_code=status.HTTP_204_NO_CONTENT,
    tags=["members"],
    summary="Remove a member, or leave the organization when user_id is yourself",
)
async def remove_member(
    user_id: uuid.UUID,
    ctx: OrgRead,
    db: DbSession,
    meta: Meta,
) -> Response:
    await service.remove_member(db, ctx, user_id=user_id, meta=meta)
    await db.commit()
    return Response(status_code=status.HTTP_204_NO_CONTENT)


# --- invitations -------------------------------------------------------------------------


@router.get(f"{ORG}/invitations", response_model=Page[InvitationOut], tags=["members"])
async def list_invitations(
    ctx: MemberWrite,
    db: DbSession,
    limit: LimitParam = DEFAULT_LIMIT,
    cursor: CursorParam = None,
) -> Page[InvitationOut]:
    return await service.list_invitations(db, ctx, limit=limit, cursor=cursor)


@router.post(
    f"{ORG}/invitations",
    response_model=InvitationCreated,
    status_code=status.HTTP_201_CREATED,
    tags=["members"],
)
async def create_invitation(
    body: InvitationCreateIn,
    ctx: MemberWrite,
    db: DbSession,
    meta: Meta,
) -> InvitationCreated:
    created = await service.create_invitation(db, ctx, email=body.email, role=body.role, meta=meta)
    await db.commit()
    return created


@router.delete(
    f"{ORG}/invitations/{{invitation_id}}",
    status_code=status.HTTP_204_NO_CONTENT,
    tags=["members"],
)
async def revoke_invitation(
    invitation_id: uuid.UUID,
    ctx: MemberWrite,
    db: DbSession,
    meta: Meta,
) -> Response:
    await service.revoke_invitation(db, ctx, invitation_id=invitation_id, meta=meta)
    await db.commit()
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.post("/invitations/accept", response_model=OrgOut, tags=["members"])
async def accept_invitation(
    body: InvitationAcceptIn, principal: SessionPrincipal, db: DbSession, meta: Meta
) -> OrgOut:
    org = await service.accept_invitation_by_token(
        db, principal=principal, token=body.token, meta=meta
    )
    await db.commit()
    return org


# --- API tokens --------------------------------------------------------------------------


@router.get(f"{ORG}/tokens", response_model=Page[ApiTokenOut], tags=["api tokens"])
async def list_tokens(
    ctx: TokenWrite,
    db: DbSession,
    limit: LimitParam = DEFAULT_LIMIT,
    cursor: CursorParam = None,
) -> Page[ApiTokenOut]:
    return await service.list_api_tokens(db, ctx, limit=limit, cursor=cursor)


@router.post(
    f"{ORG}/tokens",
    response_model=ApiTokenCreated,
    status_code=status.HTTP_201_CREATED,
    tags=["api tokens"],
)
async def create_token(
    body: ApiTokenCreateIn,
    ctx: TokenWrite,
    db: DbSession,
    meta: Meta,
) -> ApiTokenCreated:
    created = await service.create_api_token(
        db,
        ctx,
        name=body.name,
        scopes=body.scopes,
        expires_in_days=body.expires_in_days,
        meta=meta,
    )
    await db.commit()
    return created


@router.delete(
    f"{ORG}/tokens/{{token_id}}", status_code=status.HTTP_204_NO_CONTENT, tags=["api tokens"]
)
async def revoke_token(
    token_id: uuid.UUID,
    ctx: TokenWrite,
    db: DbSession,
    meta: Meta,
) -> Response:
    await service.revoke_api_token(db, ctx, token_id=token_id, meta=meta)
    await db.commit()
    return Response(status_code=status.HTTP_204_NO_CONTENT)


# --- audit -------------------------------------------------------------------------------


@router.get(f"{ORG}/audit-events", response_model=Page[AuditEventOut], tags=["audit"])
async def list_audit_events(
    ctx: AuditRead,
    db: DbSession,
    limit: LimitParam = DEFAULT_LIMIT,
    cursor: CursorParam = None,
) -> Page[AuditEventOut]:
    return await audit.list_events(db, org_id=ctx.org_id, limit=limit, cursor=cursor)
