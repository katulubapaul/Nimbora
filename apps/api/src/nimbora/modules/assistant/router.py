from __future__ import annotations

import uuid
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, Path, status

from nimbora.core.deps import DbSession, Meta
from nimbora.core.runtime import Runtime, get_runtime
from nimbora.modules.assistant import service
from nimbora.modules.assistant.schemas import AssistantStatusOut, ExplanationOut
from nimbora.modules.orgs.deps import DeploymentWrite, OrgRead, ProjectRead

router = APIRouter(tags=["assistant"])
RuntimeDep = Annotated[Runtime, Depends(get_runtime)]
TARGET = "/orgs/{org_slug}/projects/{project_slug}/{target}/{target_id}/explanation"
TargetParam = Annotated[Literal["builds", "deployments"], Path()]


def _kind(target: str) -> Literal["build", "deployment"]:
    return "build" if target == "builds" else "deployment"


@router.get("/orgs/{org_slug}/assistant", response_model=AssistantStatusOut)
async def assistant_status(ctx: OrgRead, db: DbSession, runtime: RuntimeDep) -> AssistantStatusOut:
    return await service.status(db, ctx, runtime.settings)


@router.get(TARGET, response_model=ExplanationOut)
async def get_explanation(
    project_slug: str, target: TargetParam, target_id: uuid.UUID, ctx: ProjectRead, db: DbSession
) -> ExplanationOut:
    return await service.latest(
        db, ctx, project_slug=project_slug, target=_kind(target), target_id=target_id
    )


@router.post(TARGET, response_model=ExplanationOut, status_code=status.HTTP_202_ACCEPTED)
async def explain(
    project_slug: str, target: TargetParam, target_id: uuid.UUID, ctx: DeploymentWrite,
    db: DbSession, meta: Meta, runtime: RuntimeDep,
) -> ExplanationOut:  # fmt: skip
    return await service.request(
        db, ctx, project_slug=project_slug, target=_kind(target), target_id=target_id,
        settings=runtime.settings, meta=meta, temporal=runtime.temporal,
    )  # fmt: skip
