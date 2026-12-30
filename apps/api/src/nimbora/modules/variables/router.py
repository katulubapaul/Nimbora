from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Depends, Response, status

from nimbora.core.deps import DbSession, Meta
from nimbora.core.runtime import Runtime, get_runtime
from nimbora.modules.detection import service as detection
from nimbora.modules.orgs.deps import EnvironmentRead, VariablesWrite
from nimbora.modules.variables import service
from nimbora.modules.variables.schemas import VariableIn, VariableName, VariableOut, VariablesOut

router = APIRouter(tags=["variables"])
RuntimeDep = Annotated[Runtime, Depends(get_runtime)]
ENV = "/orgs/{org_slug}/projects/{project_slug}/environments/{env_name}/variables"


@router.get(ENV, response_model=VariablesOut)
async def list_variables(
    project_slug: str, env_name: str, ctx: EnvironmentRead, db: DbSession, runtime: RuntimeDep
) -> VariablesOut:
    needed = await detection.expected_env_vars(db, ctx, project_slug)
    return await service.list_variables(
        db, ctx, project_slug=project_slug, env_name=env_name, settings=runtime.settings,
        needed=needed,
    )  # fmt: skip


@router.put(f"{ENV}/{{name}}", response_model=VariableOut)
async def set_variable(
    project_slug: str, env_name: str, name: VariableName, body: VariableIn, ctx: VariablesWrite,
    db: DbSession, meta: Meta, runtime: RuntimeDep,
) -> VariableOut:  # fmt: skip
    return await service.set_variable(
        db, ctx, project_slug=project_slug, env_name=env_name, name=name, body=body,
        settings=runtime.settings, meta=meta,
    )  # fmt: skip


@router.delete(f"{ENV}/{{name}}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_variable(
    project_slug: str, env_name: str, name: str, ctx: VariablesWrite, db: DbSession, meta: Meta
) -> Response:
    await service.delete_variable(
        db, ctx, project_slug=project_slug, env_name=env_name, name=name, meta=meta
    )
    return Response(status_code=status.HTTP_204_NO_CONTENT)
