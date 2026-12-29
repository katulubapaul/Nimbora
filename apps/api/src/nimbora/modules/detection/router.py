from __future__ import annotations

import uuid
from typing import Annotated

from fastapi import APIRouter, Depends, status

from nimbora.core.deps import DbSession, Meta
from nimbora.core.pagination import DEFAULT_LIMIT, CursorParam, LimitParam, Page
from nimbora.core.runtime import Runtime, get_runtime
from nimbora.modules.detection import service
from nimbora.modules.detection.schemas import DetectionOut
from nimbora.modules.detection.spec import AppSpecFields
from nimbora.modules.orgs.deps import ProjectRead, ProjectWrite

router = APIRouter(tags=["detection"])
BASE = "/orgs/{org_slug}/projects/{project_slug}/detections"


@router.post(
    BASE,
    response_model=DetectionOut,
    status_code=status.HTTP_202_ACCEPTED,
    summary="Analyze the project's source in the background",
)
async def request_detection(
    project_slug: str,
    ctx: ProjectWrite,
    db: DbSession,
    meta: Meta,
    runtime: Annotated[Runtime, Depends(get_runtime)],
) -> DetectionOut:
    return await service.request_detection(
        db, ctx, project_slug=project_slug, temporal=runtime.temporal, meta=meta
    )


@router.get(BASE, response_model=Page[DetectionOut])
async def list_detections(
    project_slug: str,
    ctx: ProjectRead,
    db: DbSession,
    limit: LimitParam = DEFAULT_LIMIT,
    cursor: CursorParam = None,
) -> Page[DetectionOut]:
    return await service.list_detections(
        db, ctx, project_slug=project_slug, limit=limit, cursor=cursor
    )


@router.get(f"{BASE}/{{detection_id}}", response_model=DetectionOut)
async def get_detection(
    project_slug: str, detection_id: uuid.UUID, ctx: ProjectRead, db: DbSession
) -> DetectionOut:
    return await service.get_detection(
        db, ctx, project_slug=project_slug, detection_id=detection_id
    )


@router.put(
    f"{BASE}/{{detection_id}}/confirmed-spec",
    response_model=DetectionOut,
    summary="Confirm (and optionally edit) the detected application spec",
)
async def confirm_detection(
    project_slug: str,
    detection_id: uuid.UUID,
    body: AppSpecFields,
    ctx: ProjectWrite,
    db: DbSession,
    meta: Meta,
) -> DetectionOut:
    out = await service.confirm(
        db, ctx, project_slug=project_slug, detection_id=detection_id, spec=body, meta=meta
    )
    await db.commit()
    return out
