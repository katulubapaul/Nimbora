from __future__ import annotations

import uuid
from typing import Annotated

from fastapi import APIRouter, Depends, Response, status

from nimbora.core.deps import DbSession, Meta
from nimbora.core.pagination import DEFAULT_LIMIT, CursorParam, LimitParam, Page
from nimbora.core.runtime import Runtime, get_runtime
from nimbora.modules.orgs.deps import CloudRead, CloudWrite
from nimbora.modules.providers import service
from nimbora.modules.providers.schemas import (
    CloudStatusOut,
    ConnectionIn,
    ConnectionOut,
    ConnectionUpdate,
    SetupOut,
)

router = APIRouter(tags=["cloud"])
RuntimeDep = Annotated[Runtime, Depends(get_runtime)]
BASE = "/orgs/{org_slug}/cloud"
ONE = BASE + "/connections/{connection_id}"


@router.get(f"{BASE}/status", response_model=CloudStatusOut)
async def cloud_status(ctx: CloudRead, runtime: RuntimeDep) -> CloudStatusOut:
    return service.status(runtime.settings)


@router.get(f"{BASE}/connections", response_model=Page[ConnectionOut])
async def list_connections(
    ctx: CloudRead, db: DbSession, limit: LimitParam = DEFAULT_LIMIT, cursor: CursorParam = None
) -> Page[ConnectionOut]:
    return await service.list_connections(db, ctx, limit=limit, cursor=cursor)


@router.post(f"{BASE}/connections", response_model=ConnectionOut, status_code=201)
async def create_connection(
    body: ConnectionIn, ctx: CloudWrite, db: DbSession, meta: Meta, runtime: RuntimeDep
) -> ConnectionOut:
    return await service.create(db, ctx, body, settings=runtime.settings, meta=meta)


@router.get(ONE, response_model=ConnectionOut)
async def get_connection(connection_id: uuid.UUID, ctx: CloudRead, db: DbSession) -> ConnectionOut:
    return await service.get(db, ctx, connection_id)


@router.patch(ONE, response_model=ConnectionOut)
async def update_connection(
    connection_id: uuid.UUID, body: ConnectionUpdate, ctx: CloudWrite, db: DbSession, meta: Meta
) -> ConnectionOut:
    return await service.update(db, ctx, connection_id, body, meta=meta)


@router.delete(ONE, status_code=status.HTTP_204_NO_CONTENT)
async def delete_connection(
    connection_id: uuid.UUID, ctx: CloudWrite, db: DbSession, meta: Meta
) -> Response:
    await service.delete(db, ctx, connection_id, meta=meta)
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.get(f"{ONE}/setup", response_model=SetupOut)
async def connection_setup(
    connection_id: uuid.UUID, ctx: CloudRead, db: DbSession, runtime: RuntimeDep
) -> SetupOut:
    return service.setup(await service.get(db, ctx, connection_id), runtime.settings)


@router.post(f"{ONE}/verify", response_model=ConnectionOut, status_code=202)
async def verify_connection(
    connection_id: uuid.UUID, ctx: CloudWrite, db: DbSession, meta: Meta, runtime: RuntimeDep
) -> ConnectionOut:
    return await service.request_verify(
        db, ctx, connection_id, settings=runtime.settings, temporal=runtime.temporal, meta=meta
    )
