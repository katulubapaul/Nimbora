from __future__ import annotations

from typing import Annotated

from fastapi import Depends, Request

from nimbora.core.deps import DbSession
from nimbora.core.errors import ForbiddenError, UnauthorizedError
from nimbora.core.runtime import Runtime, get_runtime
from nimbora.modules.identity import service
from nimbora.modules.identity.schemas import Principal


async def get_principal(
    request: Request, db: DbSession, runtime: Annotated[Runtime, Depends(get_runtime)]
) -> Principal:
    header = request.headers.get("authorization", "")
    scheme, _, token = header.partition(" ")
    if scheme.lower() != "bearer" or not token:
        raise UnauthorizedError("Missing bearer token.")
    principal = await service.resolve_principal(db, token.strip(), runtime.settings)
    if principal is None:
        raise UnauthorizedError("Invalid or expired token.")
    return principal


async def require_session(
    principal: Annotated[Principal, Depends(get_principal)],
) -> Principal:
    """For account-level endpoints that API tokens must not reach."""
    if not principal.is_session:
        raise ForbiddenError("This endpoint requires a signed-in user, not an API token.")
    return principal


CurrentPrincipal = Annotated[Principal, Depends(get_principal)]
SessionPrincipal = Annotated[Principal, Depends(require_session)]
