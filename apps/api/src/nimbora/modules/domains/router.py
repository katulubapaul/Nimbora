from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Depends, Path, status

from nimbora.core.deps import DbSession, Meta
from nimbora.core.runtime import Runtime, get_runtime
from nimbora.modules.domains import service
from nimbora.modules.domains.schemas import DomainIn, DomainPlanOut, DomainsOut
from nimbora.modules.orgs.deps import EnvironmentRead, InfraWrite

router = APIRouter(tags=["domains"])
RuntimeDep = Annotated[Runtime, Depends(get_runtime)]
ENV = "/orgs/{org_slug}/projects/{project_slug}/environments/{env_name}/domains"
Hostname = Annotated[str, Path(min_length=1, max_length=253)]


@router.get(ENV, response_model=DomainsOut)
async def list_domains(
    project_slug: str, env_name: str, ctx: EnvironmentRead, db: DbSession
) -> DomainsOut:
    return await service.list_domains(db, ctx, project_slug=project_slug, env_name=env_name)


@router.post(ENV, response_model=DomainsOut, status_code=status.HTTP_201_CREATED)
async def add_domain(
    project_slug: str, env_name: str, body: DomainIn, ctx: InfraWrite, db: DbSession, meta: Meta,
    runtime: RuntimeDep,
) -> DomainsOut:  # fmt: skip
    return await service.add_domain(
        db, ctx, project_slug=project_slug, env_name=env_name, hostname=body.hostname,
        settings=runtime.settings, meta=meta, temporal=runtime.temporal,
    )  # fmt: skip


@router.delete(f"{ENV}/{{hostname}}", response_model=DomainsOut)
async def remove_domain(
    project_slug: str, env_name: str, hostname: Hostname, ctx: InfraWrite, db: DbSession,
    meta: Meta, runtime: RuntimeDep,
) -> DomainsOut:  # fmt: skip
    return await service.remove_domain(
        db, ctx, project_slug=project_slug, env_name=env_name, hostname=hostname,
        settings=runtime.settings, meta=meta, temporal=runtime.temporal,
    )  # fmt: skip


@router.post(f"{ENV}/certificate-retries", response_model=DomainsOut)
async def retry_certificate(
    project_slug: str, env_name: str, ctx: InfraWrite, db: DbSession, meta: Meta,
    runtime: RuntimeDep,
) -> DomainsOut:  # fmt: skip
    return await service.retry_certificate(
        db, ctx, project_slug=project_slug, env_name=env_name, settings=runtime.settings,
        meta=meta, temporal=runtime.temporal,
    )  # fmt: skip


@router.post(f"{ENV}/plans", response_model=DomainPlanOut, status_code=status.HTTP_202_ACCEPTED)
async def plan_domains(
    project_slug: str, env_name: str, ctx: InfraWrite, db: DbSession, meta: Meta,
    runtime: RuntimeDep,
) -> DomainPlanOut:  # fmt: skip
    return await service.plan_domains(
        db, ctx, project_slug=project_slug, env_name=env_name, settings=runtime.settings,
        meta=meta, temporal=runtime.temporal,
    )  # fmt: skip
