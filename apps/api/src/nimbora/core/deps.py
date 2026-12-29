"""Request-scoped dependencies shared by all modules."""

from __future__ import annotations

import ipaddress
import uuid
from collections.abc import AsyncIterator
from dataclasses import dataclass
from typing import Annotated

from fastapi import Depends, Request
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from nimbora.core.ratelimit import RateLimiter
from nimbora.core.runtime import Runtime, get_runtime

_MAX_USER_AGENT = 512


async def get_db(runtime: Annotated[Runtime, Depends(get_runtime)]) -> AsyncIterator[AsyncSession]:
    """One session per request. Handlers commit explicitly; anything uncommitted rolls back."""
    async with runtime.db.sessionmaker() as session:
        yield session


async def set_tenant(session: AsyncSession, org_id: uuid.UUID) -> None:
    """Scope row-level security to one organization for the current transaction."""
    await session.execute(
        text("SELECT set_config('nimbora.org_id', :org_id, true)"), {"org_id": str(org_id)}
    )


@dataclass(frozen=True, slots=True)
class RequestMeta:
    request_id: str | None
    ip: str | None
    user_agent: str | None


def get_request_meta(request: Request) -> RequestMeta:
    ip: str | None = None
    if request.client is not None:
        try:
            ip = str(ipaddress.ip_address(request.client.host))
        except ValueError:
            ip = None
    user_agent = request.headers.get("user-agent")
    return RequestMeta(
        request_id=getattr(request.state, "request_id", None),
        ip=ip,
        user_agent=user_agent[:_MAX_USER_AGENT] if user_agent else None,
    )


def get_rate_limiter(runtime: Annotated[Runtime, Depends(get_runtime)]) -> RateLimiter:
    return RateLimiter(runtime.redis)


DbSession = Annotated[AsyncSession, Depends(get_db)]
Meta = Annotated[RequestMeta, Depends(get_request_meta)]
Limiter = Annotated[RateLimiter, Depends(get_rate_limiter)]
