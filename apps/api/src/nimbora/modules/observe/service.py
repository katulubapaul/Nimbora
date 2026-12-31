"""Logs and metrics (API side): ask the worker for one read and return it."""

from __future__ import annotations

import asyncio
import json
import uuid
from datetime import timedelta

from sqlalchemy.ext.asyncio import AsyncSession
from temporalio.client import WorkflowFailureError
from temporalio.exceptions import ActivityError, ApplicationError

from nimbora.core.artifacts import LocalArtifactStore
from nimbora.core.config import Settings
from nimbora.core.errors import ConflictError, ServiceUnavailableError
from nimbora.core.logging import get_logger
from nimbora.core.ratelimit import RateLimiter
from nimbora.core.temporal import TemporalConnection
from nimbora.modules.observe.schemas import (
    RANGE_SECONDS,
    LogRange,
    LogsOut,
    MetricsOut,
    MetricWindow,
)
from nimbora.modules.observe.workflow_types import USER_FACING_ERROR, ReadRequest
from nimbora.modules.orgs.schemas import OrgContext
from nimbora.modules.projects import service as projects

_log = get_logger("nimbora.observe")
_WAIT = timedelta(seconds=30)
MAX_SEARCH = 200


def _key(org_id: uuid.UUID, read_id: uuid.UUID) -> str:
    return f"orgs/{org_id}/observe/{read_id}.json"


async def _read(
    req: ReadRequest, *, store: LocalArtifactStore, temporal: TemporalConnection
) -> dict[str, object]:
    client = await temporal.client()
    try:
        await client.execute_workflow(
            "ReadObservations", req, id=f"observe-{uuid.uuid4()}",
            task_queue=temporal.task_queue, execution_timeout=_WAIT, result_type=str,
        )  # fmt: skip
    except WorkflowFailureError as exc:
        cause = exc.cause.cause if isinstance(exc.cause, ActivityError) else exc.cause
        if isinstance(cause, ApplicationError) and cause.type == USER_FACING_ERROR:
            raise ConflictError(cause.message) from exc
        _log.warning("observe_read_failed", kind=req.kind, error_type=type(cause).__name__)
        raise ServiceUnavailableError("Nimbora could not read this right now. Try again.") from exc
    except Exception as exc:
        _log.warning("observe_read_failed", kind=req.kind, error_type=type(exc).__name__)
        raise ServiceUnavailableError("Nimbora could not read this right now. Try again.") from exc
    path = store.path_for(req.result_key)
    try:
        data: dict[str, object] = json.loads(await asyncio.to_thread(path.read_text))
    finally:
        await store.delete(req.result_key)
    return data


async def _environment_id(
    db: AsyncSession, ctx: OrgContext, project_slug: str, env_name: str
) -> uuid.UUID:
    project = await projects.get_project(db, ctx, project_slug)
    env = await projects.get_environment_row(db, ctx, project, env_name)
    return env.id


async def _limit(limiter: RateLimiter, ctx: OrgContext, settings: Settings) -> None:
    who = str(ctx.principal.user_id)
    await limiter.hit(
        "observe", f"{ctx.org_id}:{who}", limit=settings.observability_reads_per_minute,
        window_seconds=60,
    )  # fmt: skip


async def logs(
    db: AsyncSession, ctx: OrgContext, *, project_slug: str, env_name: str, range_: LogRange,
    limit: int, search: str, settings: Settings, store: LocalArtifactStore,
    temporal: TemporalConnection, limiter: RateLimiter,
) -> LogsOut:  # fmt: skip
    env_id = await _environment_id(db, ctx, project_slug, env_name)
    await db.commit()
    await _limit(limiter, ctx, settings)
    req = ReadRequest(
        kind="logs", org_id=str(ctx.org_id), environment_id=str(env_id),
        result_key=_key(ctx.org_id, uuid.uuid4()), since_seconds=RANGE_SECONDS[range_],
        limit=limit, search=search.strip(),
    )  # fmt: skip
    return LogsOut.model_validate(await _read(req, store=store, temporal=temporal))


async def metrics(
    db: AsyncSession, ctx: OrgContext, *, project_slug: str, env_name: str,
    window: MetricWindow, settings: Settings, store: LocalArtifactStore,
    temporal: TemporalConnection, limiter: RateLimiter,
) -> MetricsOut:  # fmt: skip
    env_id = await _environment_id(db, ctx, project_slug, env_name)
    await db.commit()
    await _limit(limiter, ctx, settings)
    req = ReadRequest(
        kind="metrics", org_id=str(ctx.org_id), environment_id=str(env_id),
        result_key=_key(ctx.org_id, uuid.uuid4()), window_seconds=RANGE_SECONDS[window],
    )  # fmt: skip
    return MetricsOut.model_validate(await _read(req, store=store, temporal=temporal))
