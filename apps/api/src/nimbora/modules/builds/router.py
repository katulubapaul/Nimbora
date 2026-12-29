from __future__ import annotations

import uuid
from typing import Annotated

from fastapi import APIRouter, Depends, Query, status

from nimbora.core.deps import DbSession, Meta
from nimbora.core.pagination import DEFAULT_LIMIT, CursorParam, LimitParam, Page
from nimbora.core.runtime import Runtime, get_runtime
from nimbora.modules.builds import service
from nimbora.modules.builds.schemas import BuildLogOut, BuildOut, BuildsStatusOut
from nimbora.modules.orgs.deps import ProjectRead, ProjectWrite

router = APIRouter(tags=["builds"])
RuntimeDep = Annotated[Runtime, Depends(get_runtime)]
BASE = "/orgs/{org_slug}/projects/{project_slug}/builds"


@router.get("/orgs/{org_slug}/builds-status", response_model=BuildsStatusOut)
async def builds_status(ctx: ProjectRead, runtime: RuntimeDep) -> BuildsStatusOut:
    return service.status(runtime.settings)


@router.post(BASE, response_model=BuildOut, status_code=status.HTTP_202_ACCEPTED)
async def start_build(
    project_slug: str, ctx: ProjectWrite, db: DbSession, meta: Meta, runtime: RuntimeDep
) -> BuildOut:
    return await service.start_build(
        db, ctx, project_slug=project_slug, settings=runtime.settings,
        temporal=runtime.temporal, meta=meta,
    )  # fmt: skip


@router.get(BASE, response_model=Page[BuildOut])
async def list_builds(
    project_slug: str,
    ctx: ProjectRead,
    db: DbSession,
    limit: LimitParam = DEFAULT_LIMIT,
    cursor: CursorParam = None,
) -> Page[BuildOut]:
    return await service.list_builds(db, ctx, project_slug=project_slug, limit=limit, cursor=cursor)


@router.get(f"{BASE}/{{build_id}}", response_model=BuildOut)
async def get_build(
    project_slug: str, build_id: uuid.UUID, ctx: ProjectRead, db: DbSession
) -> BuildOut:
    return await service.get_build(db, ctx, project_slug=project_slug, build_id=build_id)


@router.get(f"{BASE}/{{build_id}}/logs", response_model=BuildLogOut)
async def build_logs(
    project_slug: str,
    build_id: uuid.UUID,
    ctx: ProjectRead,
    db: DbSession,
    runtime: RuntimeDep,
    offset: Annotated[int, Query(ge=0)] = 0,
) -> BuildLogOut:
    return await service.read_log(
        db, ctx, project_slug=project_slug, build_id=build_id, offset=offset,
        store=runtime.artifacts,
    )  # fmt: skip


@router.post(
    f"{BASE}/{{build_id}}/cancel", response_model=BuildOut, status_code=status.HTTP_202_ACCEPTED
)
async def cancel_build(
    project_slug: str, build_id: uuid.UUID, ctx: ProjectWrite, db: DbSession, meta: Meta,
    runtime: RuntimeDep,
) -> BuildOut:  # fmt: skip
    return await service.cancel_build(
        db, ctx, project_slug=project_slug, build_id=build_id, temporal=runtime.temporal, meta=meta
    )
