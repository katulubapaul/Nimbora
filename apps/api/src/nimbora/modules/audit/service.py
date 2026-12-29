"""Audit log. Callers must never put secrets (passwords, tokens) into ``metadata``."""

from __future__ import annotations

import uuid
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from nimbora.core.deps import RequestMeta
from nimbora.core.pagination import Page, paginate
from nimbora.modules.audit.models import AuditEvent
from nimbora.modules.audit.schemas import Actor, AuditEventOut, Outcome


def record(
    db: AsyncSession,
    *,
    meta: RequestMeta,
    actor: Actor,
    action: str,
    org_id: uuid.UUID | None = None,
    target_type: str | None = None,
    target_id: uuid.UUID | str | None = None,
    outcome: Outcome = "success",
    metadata: dict[str, Any] | None = None,
) -> None:
    """Add an audit event to the session; it is written in the caller's transaction."""
    db.add(
        AuditEvent(
            org_id=org_id,
            actor_type=actor.type,
            actor_id=actor.id,
            on_behalf_of_user_id=actor.on_behalf_of_user_id,
            action=action,
            target_type=target_type,
            target_id=str(target_id) if target_id is not None else None,
            outcome=outcome,
            request_id=meta.request_id,
            ip=meta.ip,
            user_agent=meta.user_agent,
            metadata_=metadata or {},
        )
    )


async def list_events(
    db: AsyncSession, *, org_id: uuid.UUID, limit: int, cursor: uuid.UUID | None
) -> Page[AuditEventOut]:
    stmt = select(AuditEvent).where(AuditEvent.org_id == org_id)
    rows, next_cursor = await paginate(
        db, stmt, AuditEvent.id, limit=limit, cursor=cursor, newest_first=True
    )
    items = [
        AuditEventOut.model_validate(
            {
                **{c: getattr(r, c) for c in AuditEventOut.model_fields if c != "metadata"},
                "ip": str(r.ip) if r.ip is not None else None,
                "metadata": r.metadata_,
            }
        )
        for r in rows
    ]
    return Page[AuditEventOut](items=items, next_cursor=next_cursor)
