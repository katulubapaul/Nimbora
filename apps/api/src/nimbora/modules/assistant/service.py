"""AI explanations (API side): ask for one, read it. The worker does the rest."""

from __future__ import annotations

import uuid
from datetime import timedelta
from typing import Literal

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from nimbora.core.config import Settings
from nimbora.core.db import utcnow
from nimbora.core.deps import RequestMeta
from nimbora.core.errors import (
    ConflictError,
    NotFoundError,
    RateLimitedError,
    ServiceUnavailableError,
)
from nimbora.core.temporal import TemporalConnection
from nimbora.modules.assistant.models import Explanation
from nimbora.modules.assistant.schemas import AssistantStatusOut, ExplanationOut
from nimbora.modules.assistant.workflow_types import ExplainRef
from nimbora.modules.audit import service as audit
from nimbora.modules.builds import service as builds
from nimbora.modules.deployments import service as deployments
from nimbora.modules.orgs import service as orgs
from nimbora.modules.orgs.schemas import OrgContext
from nimbora.modules.projects import service as projects

Target = Literal["build", "deployment"]


def model_name(settings: Settings) -> str | None:
    if settings.ai_provider == "bedrock":
        return settings.ai_bedrock_model_id
    if settings.ai_provider == "openai":
        return settings.ai_openai_model
    return None


async def status(db: AsyncSession, ctx: OrgContext, settings: Settings) -> AssistantStatusOut:
    problem = settings.ai_configured
    enabled = await orgs.ai_enabled(db, ctx.org_id)
    reason = problem or (
        None if enabled else "An admin has not turned on AI for this organization."
    )
    model = None if problem else model_name(settings)
    return AssistantStatusOut(
        available=problem is None and enabled,
        configured=problem is None,
        enabled=enabled,
        provider=None if problem else settings.ai_provider,
        model=model,
        reason=reason,
    )


async def _target(
    db: AsyncSession, ctx: OrgContext, project_slug: str, target: Target, target_id: uuid.UUID
) -> uuid.UUID:
    project = await projects.get_project(db, ctx, project_slug)
    if target == "build":
        b = await builds.failure_context(db, ctx.org_id, target_id)
        if b is None or b[0] != project.id:
            raise NotFoundError("Build not found.")
        if b[1] != "failed":
            raise ConflictError("Only failed builds can be explained.")
    else:
        d = await deployments.failure_context(db, ctx.org_id, target_id)
        if d is None or d[0] != project.id:
            raise NotFoundError("Deployment not found.")
        if d[2] != "failed":
            raise ConflictError("Only failed deployments can be explained.")
    return project.id


def _out(row: Explanation) -> ExplanationOut:
    return ExplanationOut.model_validate(row, from_attributes=True)


async def latest(
    db: AsyncSession, ctx: OrgContext, *, project_slug: str, target: Target, target_id: uuid.UUID
) -> ExplanationOut:
    project = await projects.get_project(db, ctx, project_slug)
    row = (
        await db.execute(
            select(Explanation)
            .where(
                Explanation.org_id == ctx.org_id,
                Explanation.project_id == project.id,
                Explanation.target_type == target,
                Explanation.target_id == target_id,
            )
            .order_by(Explanation.created_at.desc())
            .limit(1)
        )
    ).scalar_one_or_none()
    if row is None:
        raise NotFoundError("Not explained yet.")
    return _out(row)


async def request(
    db: AsyncSession, ctx: OrgContext, *, project_slug: str, target: Target,
    target_id: uuid.UUID, settings: Settings, meta: RequestMeta, temporal: TemporalConnection,
) -> ExplanationOut:  # fmt: skip
    problem = settings.ai_configured
    if problem:
        raise ServiceUnavailableError(problem)
    if not await orgs.ai_enabled(db, ctx.org_id):
        raise ConflictError("An admin has not turned on AI for this organization (Settings).")
    project_id = await _target(db, ctx, project_slug, target, target_id)
    await orgs.lock_org(db, ctx.org_id)
    recent = (
        await db.execute(
            select(func.count())
            .select_from(Explanation)
            .where(
                Explanation.org_id == ctx.org_id,
                Explanation.created_at > utcnow() - timedelta(hours=1),
            )
        )
    ).scalar_one()
    if recent >= settings.ai_explanations_per_hour:
        raise RateLimitedError(retry_after=600)
    running = (
        await db.execute(
            select(func.count())
            .select_from(Explanation)
            .where(
                Explanation.org_id == ctx.org_id,
                Explanation.target_id == target_id,
                Explanation.status.in_(("queued", "running")),
            )
        )
    ).scalar_one()
    if running:
        raise ConflictError("An explanation of this is already being written.")
    client = await temporal.client()
    row = Explanation(
        org_id=ctx.org_id, project_id=project_id, target_type=target, target_id=target_id,
        status="queued", requested_by_user_id=ctx.principal.user_id, input_chars=0, redactions=0,
    )  # fmt: skip
    db.add(row)
    await db.flush()
    audit.record(
        db, meta=meta, actor=ctx.principal.actor(), action="ai.explain", org_id=ctx.org_id,
        target_type=target, target_id=target_id,
        metadata={"provider": settings.ai_provider, "model": model_name(settings)},
    )  # fmt: skip
    out = _out(row)
    await db.commit()
    try:
        await client.start_workflow(
            "ExplainFailure", ExplainRef(str(ctx.org_id), str(row.id)),
            id=f"explain-{row.id}", task_queue=temporal.task_queue,
        )  # fmt: skip
    except Exception as exc:
        raise ServiceUnavailableError("The workflow service is unavailable. Try again.") from exc
    return out
