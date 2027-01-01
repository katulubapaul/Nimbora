"""Costs (API side): what was read from Cost Explorer, per environment and connection."""

from __future__ import annotations

import uuid
from datetime import UTC, date, datetime, timedelta

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from nimbora.core.deps import RequestMeta
from nimbora.core.errors import ConflictError, NimboraError, ServiceUnavailableError
from nimbora.core.temporal import TemporalConnection
from nimbora.modules.audit import service as audit
from nimbora.modules.costs.models import CostEntry, CostSync
from nimbora.modules.costs.schemas import (
    ConnectionCosts,
    CostsOut,
    EnvironmentCost,
    EnvironmentCostsOut,
    SharedCost,
)
from nimbora.modules.costs.workflow_types import ConnectionRef
from nimbora.modules.infra import service as infra
from nimbora.modules.orgs.schemas import OrgContext
from nimbora.modules.projects import service as projects
from nimbora.modules.providers import service as providers

MIN_REFRESH_INTERVAL = timedelta(hours=1)
ENVIRONMENT_KINDS = ("service", "postgres", "site")


def today() -> date:
    return datetime.now(UTC).date()


def month_bounds(day: date) -> tuple[date, date]:
    """(first day of ``day``'s month, first day of the previous month)."""
    first = day.replace(day=1)
    return first, (first - timedelta(days=1)).replace(day=1)


async def month_to_date(
    db: AsyncSession, org_id: uuid.UUID, environment_id: uuid.UUID, day: date | None = None
) -> float | None:
    """An environment's cost this month, or None if nothing was read for it yet."""
    first, _ = month_bounds(day or today())
    total, count = (
        await db.execute(
            select(func.coalesce(func.sum(CostEntry.amount), 0.0), func.count()).where(
                CostEntry.org_id == org_id,
                CostEntry.environment_id == environment_id,
                CostEntry.day >= first,
            )
        )
    ).one()
    if count:
        return round(float(total), 2)
    synced = (
        await db.execute(
            select(func.count())
            .select_from(CostSync)
            .where(CostSync.org_id == org_id, CostSync.status == "ok")
        )
    ).scalar_one()
    return 0.0 if synced else None  # read, but nothing billed yet for this environment


async def _sync(db: AsyncSession, org_id: uuid.UUID, connection_id: uuid.UUID) -> CostSync | None:
    return (
        await db.execute(
            select(CostSync).where(
                CostSync.org_id == org_id, CostSync.connection_id == connection_id
            )
        )
    ).scalar_one_or_none()


async def list_costs(db: AsyncSession, ctx: OrgContext) -> CostsOut:
    first, previous = month_bounds(today())
    out: list[ConnectionCosts] = []
    for cid in await infra.connections_with_stacks(db, ctx.org_id):
        try:
            conn = await providers.connection_for_infra(db, ctx.org_id, cid)
        except NimboraError:
            continue  # not verified any more: nothing can be read
        sync = await _sync(db, ctx.org_id, cid)
        stacks = await infra.stack_index(db, ctx.org_id, cid)
        rows = (
            await db.execute(
                select(CostEntry).where(
                    CostEntry.org_id == ctx.org_id,
                    CostEntry.connection_id == cid,
                    CostEntry.day >= previous,
                )
            )
        ).scalars()
        envs: dict[uuid.UUID, list[float]] = {}
        shared: dict[str, list[float]] = {}
        totals, unattributed = [0.0, 0.0], 0.0
        currency = "USD"
        for r in rows:
            currency = r.currency
            slot = 0 if r.day >= first else 1
            totals[slot] += r.amount
            if r.environment_id is not None:
                envs.setdefault(r.environment_id, [0.0, 0.0])[slot] += r.amount
            elif r.stack_kind is not None:
                name = stacks.get(r.stack_key, (r.stack_kind, None, r.stack_key))[2]
                shared.setdefault(name, [0.0, 0.0])[slot] += r.amount
            elif slot == 0:
                unattributed += r.amount
        env_rows = []
        for env_id, (mtd, prev) in sorted(envs.items(), key=lambda kv: -kv[1][0]):
            names = await projects.environment_names(db, ctx.org_id, env_id)
            env_rows.append(
                EnvironmentCost(
                    environment_id=env_id,
                    project=names[0] if names else None,
                    environment=names[1] if names else None,
                    month_to_date=round(mtd, 2),
                    previous_month=round(prev, 2),
                )
            )
        out.append(
            ConnectionCosts(
                connection_id=cid,
                name=conn.name,
                costs_ready=conn.costs_ready,
                status=sync.status if sync else "never",  # type: ignore[arg-type]
                refreshed_at=sync.refreshed_at if sync else None,
                tag_status=sync.tag_status if sync else "unknown",  # type: ignore[arg-type]
                error=sync.error if sync else None,
                currency=currency,
                month_to_date=round(totals[0], 2),
                previous_month=round(totals[1], 2),
                environments=env_rows,
                shared=[
                    SharedCost(name=n, month_to_date=round(m, 2), previous_month=round(p, 2))
                    for n, (m, p) in sorted(shared.items())
                ],
                unattributed_month_to_date=round(unattributed, 2),
            )
        )
    return CostsOut(month=first.strftime("%Y-%m"), connections=out)


async def environment_costs(
    db: AsyncSession, ctx: OrgContext, *, project_slug: str, env_name: str
) -> EnvironmentCostsOut:
    project = await projects.get_project(db, ctx, project_slug)
    env = await projects.get_environment_row(db, ctx, project, env_name)
    first, previous = month_bounds(today())
    rows = list(
        (
            await db.execute(
                select(CostEntry)
                .where(
                    CostEntry.org_id == ctx.org_id,
                    CostEntry.environment_id == env.id,
                    CostEntry.day >= previous,
                )
                .order_by(CostEntry.day)
            )
        ).scalars()
    )
    target = await infra.domain_target(db, ctx.org_id, env.id)
    if not rows:
        reason = (
            "Local deployments run on your own host; Nimbora has no cost to show."
            if target is None
            else "No costs read yet. They appear after the daily refresh (or Refresh costs on "
            "the Cloud page), once AWS reports costs by the nimbora-stack tag."
        )
        return EnvironmentCostsOut(
            available=False, reason=reason, currency="USD", month_to_date=0, previous_month=0,
            daily=[], estimated=False, refreshed_at=None,
        )  # fmt: skip
    daily: dict[date, float] = {}
    prev = 0.0
    for r in rows:
        if r.day >= first:
            daily[r.day] = daily.get(r.day, 0.0) + r.amount
        else:
            prev += r.amount
    sync = await _sync(db, ctx.org_id, rows[-1].connection_id)
    return EnvironmentCostsOut(
        available=True, reason=None, currency=rows[-1].currency,
        month_to_date=round(sum(daily.values()), 2), previous_month=round(prev, 2),
        daily=[(d, round(v, 2)) for d, v in sorted(daily.items())],
        estimated=any(r.estimated for r in rows if r.day >= first),
        refreshed_at=sync.refreshed_at if sync else None,
    )  # fmt: skip


async def request_refresh(
    db: AsyncSession, ctx: OrgContext, connection_id: uuid.UUID, *, meta: RequestMeta,
    temporal: TemporalConnection,
) -> None:  # fmt: skip
    conn = await providers.connection_for_infra(db, ctx.org_id, connection_id)
    if not conn.costs_ready:
        raise ConflictError(
            "This connection's role predates costs. Update the CloudFormation stack with the "
            "current template (5f-1), then verify the connection again."
        )
    sync = await _sync(db, ctx.org_id, connection_id)
    now = datetime.now(UTC)
    if sync is not None and sync.status == "running":
        raise ConflictError("Costs are being read right now.")
    if sync is not None and sync.refreshed_at and now - sync.refreshed_at < MIN_REFRESH_INTERVAL:
        raise ConflictError(
            "Costs were read less than an hour ago (AWS charges per request and updates them a "
            "few times a day)."
        )
    client = await temporal.client()
    audit.record(
        db, meta=meta, actor=ctx.principal.actor(), action="costs.refresh", org_id=ctx.org_id,
        target_type="cloud_connection", target_id=connection_id,
    )  # fmt: skip
    await db.commit()
    try:
        await client.start_workflow(
            "RefreshCosts", ConnectionRef(str(ctx.org_id), str(connection_id)),
            id=f"costs-{connection_id}", task_queue=temporal.task_queue,
        )  # fmt: skip
    except Exception as exc:
        if type(exc).__name__ == "WorkflowAlreadyStartedError":
            raise ConflictError("Costs are being read right now.") from exc
        raise ServiceUnavailableError("The workflow service is unavailable. Try again.") from exc
