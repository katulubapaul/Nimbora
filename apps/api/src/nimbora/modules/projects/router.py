from __future__ import annotations

from fastapi import APIRouter, Response, status

from nimbora.core.deps import DbSession, Meta
from nimbora.core.errors import ForbiddenError
from nimbora.core.pagination import DEFAULT_LIMIT, CursorParam, LimitParam, Page
from nimbora.modules.orgs.deps import (
    EnvironmentRead,
    EnvironmentWrite,
    ProjectDelete,
    ProjectRead,
    ProjectWrite,
)
from nimbora.modules.orgs.permissions import Permission
from nimbora.modules.projects import service
from nimbora.modules.projects.schemas import (
    EnvironmentCreateIn,
    EnvironmentOut,
    EnvironmentUpdateIn,
    ProjectCreateIn,
    ProjectOut,
    ProjectUpdateIn,
)

router = APIRouter(tags=["projects"])
PROJECTS = "/orgs/{org_slug}/projects"
PROJECT = PROJECTS + "/{project_slug}"
ENVS = PROJECT + "/environments"
ENV = ENVS + "/{env_name}"
NO_CONTENT = status.HTTP_204_NO_CONTENT


@router.get(PROJECTS, response_model=Page[ProjectOut])
async def list_projects(
    ctx: ProjectRead,
    db: DbSession,
    limit: LimitParam = DEFAULT_LIMIT,
    cursor: CursorParam = None,
) -> Page[ProjectOut]:
    return await service.list_projects(db, ctx, limit=limit, cursor=cursor)


@router.post(PROJECTS, response_model=ProjectOut, status_code=status.HTTP_201_CREATED)
async def create_project(
    body: ProjectCreateIn, ctx: ProjectWrite, db: DbSession, meta: Meta
) -> ProjectOut:
    project = await service.create_project(
        db, ctx, slug=body.slug, name=body.name, description=body.description, meta=meta
    )
    await db.commit()
    return project


@router.get(PROJECT, response_model=ProjectOut)
async def get_project(project_slug: str, ctx: ProjectRead, db: DbSession) -> ProjectOut:
    return ProjectOut.model_validate(await service.get_project(db, ctx, project_slug))


@router.patch(PROJECT, response_model=ProjectOut)
async def update_project(
    project_slug: str, body: ProjectUpdateIn, ctx: ProjectWrite, db: DbSession, meta: Meta
) -> ProjectOut:
    project = await service.update_project(
        db, ctx, slug=project_slug, changes=body.model_dump(exclude_unset=True), meta=meta
    )
    await db.commit()
    return project


@router.delete(PROJECT, status_code=NO_CONTENT)
async def delete_project(
    project_slug: str, ctx: ProjectDelete, db: DbSession, meta: Meta
) -> Response:
    await service.delete_project(db, ctx, slug=project_slug, meta=meta)
    await db.commit()
    return Response(status_code=NO_CONTENT)


@router.get(ENVS, response_model=Page[EnvironmentOut], tags=["environments"])
async def list_environments(
    project_slug: str,
    ctx: EnvironmentRead,
    db: DbSession,
    limit: LimitParam = DEFAULT_LIMIT,
    cursor: CursorParam = None,
) -> Page[EnvironmentOut]:
    return await service.list_environments(
        db, ctx, project_slug=project_slug, limit=limit, cursor=cursor
    )


@router.post(
    ENVS,
    response_model=EnvironmentOut,
    status_code=status.HTTP_201_CREATED,
    tags=["environments"],
)
async def create_environment(
    project_slug: str, body: EnvironmentCreateIn, ctx: EnvironmentWrite, db: DbSession, meta: Meta
) -> EnvironmentOut:
    env = await service.create_environment(
        db,
        ctx,
        project_slug=project_slug,
        name=body.name,
        kind=body.kind,
        protected=body.protected,
        block_critical=body.block_critical,
        meta=meta,
    )
    await db.commit()
    return env


@router.get(ENV, response_model=EnvironmentOut, tags=["environments"])
async def get_environment(
    project_slug: str, env_name: str, ctx: EnvironmentRead, db: DbSession
) -> EnvironmentOut:
    return await service.get_environment(db, ctx, project_slug=project_slug, name=env_name)


@router.patch(ENV, response_model=EnvironmentOut, tags=["environments"])
async def update_environment(
    project_slug: str,
    env_name: str,
    body: EnvironmentUpdateIn,
    ctx: EnvironmentWrite,
    db: DbSession,
    meta: Meta,
) -> EnvironmentOut:
    changes = body.model_dump(exclude_unset=True, exclude_none=True)
    if ({"app_size", "app_tasks"} & changes.keys()) and not ctx.can(Permission.INFRA_WRITE):
        raise ForbiddenError("Changing the app's size needs the 'infra:write' permission.")
    env = await service.update_environment(
        db,
        ctx,
        project_slug=project_slug,
        name=env_name,
        changes=changes,
        meta=meta,
    )
    await db.commit()
    return env


@router.delete(ENV, status_code=NO_CONTENT, tags=["environments"])
async def delete_environment(
    project_slug: str, env_name: str, ctx: ProjectDelete, db: DbSession, meta: Meta
) -> Response:
    await service.delete_environment(db, ctx, project_slug=project_slug, name=env_name, meta=meta)
    await db.commit()
    return Response(status_code=NO_CONTENT)
