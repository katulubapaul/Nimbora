from __future__ import annotations

import uuid
from typing import Annotated

from fastapi import APIRouter, Depends, status

from nimbora.core.deps import DbSession, Meta
from nimbora.core.runtime import Runtime, get_runtime
from nimbora.modules.costs import service
from nimbora.modules.costs.schemas import CostsOut, EnvironmentCostsOut
from nimbora.modules.orgs.deps import CloudRead, CloudWrite, EnvironmentRead

router = APIRouter(tags=["costs"])
RuntimeDep = Annotated[Runtime, Depends(get_runtime)]


@router.get("/orgs/{org_slug}/costs", response_model=CostsOut)
async def list_costs(ctx: CloudRead, db: DbSession) -> CostsOut:
    return await service.list_costs(db, ctx)


@router.get(
    "/orgs/{org_slug}/projects/{project_slug}/environments/{env_name}/costs",
    response_model=EnvironmentCostsOut,
)
async def environment_costs(
    project_slug: str, env_name: str, ctx: EnvironmentRead, db: DbSession
) -> EnvironmentCostsOut:
    return await service.environment_costs(db, ctx, project_slug=project_slug, env_name=env_name)


@router.post(
    "/orgs/{org_slug}/cloud/connections/{connection_id}/cost-refreshes",
    status_code=status.HTTP_202_ACCEPTED,
)
async def refresh(
    connection_id: uuid.UUID, ctx: CloudWrite, db: DbSession, meta: Meta, runtime: RuntimeDep
) -> dict[str, str]:
    await service.request_refresh(db, ctx, connection_id, meta=meta, temporal=runtime.temporal)
    return {"status": "started"}
