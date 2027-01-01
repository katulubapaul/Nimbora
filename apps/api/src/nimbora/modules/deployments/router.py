from __future__ import annotations

import uuid
from typing import Annotated

from fastapi import APIRouter, Depends, status

from nimbora.core.deps import DbSession, Meta
from nimbora.core.pagination import DEFAULT_LIMIT, CursorParam, LimitParam, Page
from nimbora.core.runtime import Runtime, get_runtime
from nimbora.modules.deployments import service
from nimbora.modules.deployments.schemas import (
    DeployIn,
    DeploymentOut,
    EnvironmentStatusOut,
    ReleaseOut,
)
from nimbora.modules.orgs.deps import DeploymentApprove, DeploymentWrite, EnvironmentRead

router = APIRouter(tags=["deployments"])
RuntimeDep = Annotated[Runtime, Depends(get_runtime)]
ENV = "/orgs/{org_slug}/projects/{project_slug}/environments/{env_name}"


@router.get(f"{ENV}/status", response_model=EnvironmentStatusOut)
async def environment_status(
    project_slug: str, env_name: str, ctx: EnvironmentRead, db: DbSession, runtime: RuntimeDep
) -> EnvironmentStatusOut:
    return await service.environment_status(
        db, ctx, project_slug=project_slug, env_name=env_name, settings=runtime.settings
    )


@router.get(f"{ENV}/releases", response_model=Page[ReleaseOut])
async def list_releases(
    project_slug: str,
    env_name: str,
    ctx: EnvironmentRead,
    db: DbSession,
    limit: LimitParam = DEFAULT_LIMIT,
    cursor: CursorParam = None,
) -> Page[ReleaseOut]:
    return await service.list_releases(
        db, ctx, project_slug=project_slug, env_name=env_name, limit=limit, cursor=cursor
    )


@router.get(f"{ENV}/deployments", response_model=Page[DeploymentOut])
async def list_deployments(
    project_slug: str,
    env_name: str,
    ctx: EnvironmentRead,
    db: DbSession,
    limit: LimitParam = DEFAULT_LIMIT,
    cursor: CursorParam = None,
) -> Page[DeploymentOut]:
    return await service.list_deployments(
        db, ctx, project_slug=project_slug, env_name=env_name, limit=limit, cursor=cursor
    )


@router.post(
    f"{ENV}/deployments", response_model=DeploymentOut, status_code=status.HTTP_202_ACCEPTED
)
async def deploy(
    project_slug: str,
    env_name: str,
    body: DeployIn,
    ctx: DeploymentWrite,
    db: DbSession,
    meta: Meta,
    runtime: RuntimeDep,
) -> DeploymentOut:
    return await service.request_deployment(
        db,
        ctx,
        project_slug=project_slug,
        env_name=env_name,
        build_id=body.build_id,
        release_id=body.release_id,
        settings=runtime.settings,
        temporal=runtime.temporal,
        meta=meta,
    )


@router.get(f"{ENV}/deployments/{{deployment_id}}", response_model=DeploymentOut)
async def get_deployment(
    project_slug: str, env_name: str, deployment_id: uuid.UUID, ctx: EnvironmentRead, db: DbSession
) -> DeploymentOut:
    return await service.get_deployment(
        db, ctx, project_slug=project_slug, env_name=env_name, deployment_id=deployment_id
    )


@router.post(f"{ENV}/deployments/{{deployment_id}}/approve", response_model=DeploymentOut)
async def approve(
    project_slug: str,
    env_name: str,
    deployment_id: uuid.UUID,
    ctx: DeploymentApprove,
    db: DbSession,
    meta: Meta,
    runtime: RuntimeDep,
) -> DeploymentOut:
    return await service.decide(
        db,
        ctx,
        project_slug=project_slug,
        env_name=env_name,
        deployment_id=deployment_id,
        approve=True,
        temporal=runtime.temporal,
        meta=meta,
        settings=runtime.settings,
    )


@router.post(f"{ENV}/deployments/{{deployment_id}}/reject", response_model=DeploymentOut)
async def reject(
    project_slug: str,
    env_name: str,
    deployment_id: uuid.UUID,
    ctx: DeploymentApprove,
    db: DbSession,
    meta: Meta,
    runtime: RuntimeDep,
) -> DeploymentOut:
    return await service.decide(
        db,
        ctx,
        project_slug=project_slug,
        env_name=env_name,
        deployment_id=deployment_id,
        approve=False,
        temporal=runtime.temporal,
        meta=meta,
    )
