from __future__ import annotations

import uuid
from typing import Annotated

from fastapi import APIRouter, Depends, status

from nimbora.core.deps import DbSession, Meta
from nimbora.core.runtime import Runtime, get_runtime
from nimbora.modules.orgs.deps import DeploymentWrite, ProjectRead
from nimbora.modules.scans import service
from nimbora.modules.scans.schemas import ScanOut, ScansOut, ScanSummary

router = APIRouter(tags=["scans"])
RuntimeDep = Annotated[Runtime, Depends(get_runtime)]
PROJECT = "/orgs/{org_slug}/projects/{project_slug}"


@router.get(f"{PROJECT}/scans", response_model=ScansOut)
async def list_scans(
    project_slug: str, ctx: ProjectRead, db: DbSession, runtime: RuntimeDep
) -> ScansOut:
    return await service.list_scans(db, ctx, project_slug=project_slug, settings=runtime.settings)


@router.get(f"{PROJECT}/builds/{{build_id}}/scan", response_model=ScanOut)
async def get_scan(
    project_slug: str, build_id: uuid.UUID, ctx: ProjectRead, db: DbSession
) -> ScanOut:
    return await service.get_scan(db, ctx, project_slug=project_slug, build_id=build_id)


@router.post(
    f"{PROJECT}/builds/{{build_id}}/scans",
    response_model=ScanSummary,
    status_code=status.HTTP_202_ACCEPTED,
)
async def request_scan(
    project_slug: str, build_id: uuid.UUID, ctx: DeploymentWrite, db: DbSession, meta: Meta,
    runtime: RuntimeDep,
) -> ScanSummary:  # fmt: skip
    return await service.request_scan(
        db, ctx, project_slug=project_slug, build_id=build_id, settings=runtime.settings,
        meta=meta, temporal=runtime.temporal,
    )  # fmt: skip
