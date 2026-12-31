from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Depends, Query

from nimbora.core.deps import DbSession
from nimbora.core.ratelimit import RateLimiter
from nimbora.core.runtime import Runtime, get_runtime
from nimbora.modules.observe import service
from nimbora.modules.observe.schemas import LogRange, LogsOut, MetricsOut, MetricWindow
from nimbora.modules.orgs.deps import EnvironmentRead, LogsRead

router = APIRouter(tags=["observe"])
RuntimeDep = Annotated[Runtime, Depends(get_runtime)]
ENV = "/orgs/{org_slug}/projects/{project_slug}/environments/{env_name}"


@router.get(f"{ENV}/logs", response_model=LogsOut)
async def logs(
    project_slug: str, env_name: str, ctx: LogsRead, db: DbSession, runtime: RuntimeDep,
    range_: Annotated[LogRange, Query(alias="range")] = "1h",
    limit: Annotated[int, Query(ge=1, le=2000)] = 500,
    search: Annotated[str, Query(max_length=service.MAX_SEARCH, pattern=r'^[^"\x00-\x1f]*$')] = "",
) -> LogsOut:  # fmt: skip
    return await service.logs(
        db, ctx, project_slug=project_slug, env_name=env_name, range_=range_, limit=limit,
        search=search, settings=runtime.settings, store=runtime.artifacts,
        temporal=runtime.temporal, limiter=RateLimiter(runtime.redis),
    )  # fmt: skip


@router.get(f"{ENV}/metrics", response_model=MetricsOut)
async def metrics(
    project_slug: str, env_name: str, ctx: EnvironmentRead, db: DbSession, runtime: RuntimeDep,
    window: Annotated[MetricWindow, Query()] = "1h",
) -> MetricsOut:  # fmt: skip
    return await service.metrics(
        db, ctx, project_slug=project_slug, env_name=env_name, window=window,
        settings=runtime.settings, store=runtime.artifacts, temporal=runtime.temporal,
        limiter=RateLimiter(runtime.redis),
    )  # fmt: skip
