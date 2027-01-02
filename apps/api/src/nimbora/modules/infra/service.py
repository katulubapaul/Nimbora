"""Infrastructure stacks and plans. The API never runs OpenTofu or calls AWS."""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from datetime import timedelta

import anyio
from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from nimbora.core import events
from nimbora.core.artifacts import LocalArtifactStore
from nimbora.core.db import utcnow
from nimbora.core.deps import RequestMeta, set_tenant
from nimbora.core.errors import (
    ConflictError,
    ForbiddenError,
    NimboraError,
    NotFoundError,
    ServiceUnavailableError,
)
from nimbora.core.ids import uuid7
from nimbora.core.logging import get_logger
from nimbora.core.pagination import Page, paginate
from nimbora.core.temporal import TemporalConnection
from nimbora.modules.audit import service as audit
from nimbora.modules.infra.models import OPEN_PLAN_STATUSES, InfraPlan, InfraStack
from nimbora.modules.infra.schemas import (
    DecisionIn,
    DestroyPlanIn,
    NetworkPlanIn,
    PlanLogOut,
    PlanOut,
    PostgresPlanIn,
    ServicePlanIn,
    SitePlanIn,
    StackOut,
)
from nimbora.modules.infra.workflow_types import PlanRef, StackRef
from nimbora.modules.orgs import service as orgs
from nimbora.modules.orgs.schemas import OrgContext
from nimbora.modules.projects import service as projects
from nimbora.modules.providers import service as providers
from nimbora.modules.providers.aws import templates

_log = get_logger("nimbora.infra")
PLAN_TTL = timedelta(hours=24)


class InfraConfirmError(NimboraError):
    status_code = 422
    code = "confirmation-required"
    title = "Confirmation required"


LISTENER_PORTS = range(10001, 11000)


def stack_name(stack: InfraStack) -> str:
    return f"{stack.kind}-{stack.label}"


@dataclass(frozen=True, slots=True)
class AwsTarget:
    """What deployments need to run a release on ECS (from the stacks' outputs)."""

    connection: providers.InfraConnection
    region: str
    repository_name: str
    repository_url: str
    log_group: str
    cluster_arn: str
    service_name: str
    task_family: str
    target_group_arn: str
    url: str
    database: DatabaseEnv | None = None


@dataclass(frozen=True, slots=True)
class SiteTarget:
    """What deployments need to publish a static release to S3 + CloudFront."""

    connection: providers.InfraConnection
    region: str
    bucket: str
    distribution_id: str
    url: str


@dataclass(frozen=True, slots=True)
class DatabaseEnv:
    """How the app reaches its database. The password stays in Secrets Manager: ECS injects it
    at task start from ``secret_arn`` (JSON key ``password``)."""

    host: str
    port: int
    name: str
    username: str
    secret_arn: str


def plan_key(org_id: uuid.UUID, plan_id: uuid.UUID) -> str:
    return f"infra/{org_id}/{plan_id}.tfplan"


def log_key(org_id: uuid.UUID, plan_id: uuid.UUID) -> str:
    return f"infra/{org_id}/{plan_id}.log"


def _stack_out(stack: InfraStack, open_plan_id: uuid.UUID | None) -> StackOut:
    return StackOut.model_validate(
        {
            "id": stack.id, "name": stack_name(stack), "connection_id": stack.connection_id,
            "kind": stack.kind, "region": stack.region, "status": stack.status,
            "environment_id": stack.environment_id, "listener_port": stack.listener_port,
            "spec": stack.spec or {}, "outputs": stack.outputs or {},
            "last_applied_at": stack.last_applied_at, "open_plan_id": open_plan_id,
            "drift_status": stack.drift_status, "drift": stack.drift or [],
            "drift_checked_at": stack.drift_checked_at, "drift_error": stack.drift_error,
            "created_at": stack.created_at,
        }
    )  # fmt: skip


async def _open_plan_ids(
    db: AsyncSession, stack_ids: list[uuid.UUID]
) -> dict[uuid.UUID, uuid.UUID]:
    if not stack_ids:
        return {}
    rows = await db.execute(
        select(InfraPlan.stack_id, InfraPlan.id).where(
            InfraPlan.stack_id.in_(stack_ids), InfraPlan.status.in_(OPEN_PLAN_STATUSES)
        )
    )
    return {stack: plan for stack, plan in rows.all()}  # noqa: C416 - rows are Row objects


async def _plan_out(db: AsyncSession, ctx: OrgContext | None, plan: InfraPlan) -> PlanOut:
    stack = await db.get(InfraStack, plan.stack_id)
    out = PlanOut.model_validate(plan)
    out.stack_name = stack_name(stack) if stack else "?"
    if (
        ctx is not None
        and plan.status == "awaiting_approval"
        and plan.requested_by_user_id == ctx.principal.user_id
    ):
        out.can_self_approve = (
            await orgs.count_approvers(db, ctx.org_id, excluding=ctx.principal.user_id) == 0
        )
    return out


def _expired(plan: InfraPlan) -> bool:
    return plan.status == "awaiting_approval" and plan.expires_at <= utcnow()


async def _get_stack(db: AsyncSession, ctx: OrgContext, stack_id: uuid.UUID) -> InfraStack:
    stack = (
        await db.execute(
            select(InfraStack).where(InfraStack.org_id == ctx.org_id, InfraStack.id == stack_id)
        )
    ).scalar_one_or_none()
    if stack is None:
        raise NotFoundError("Stack not found.")
    return stack


async def _get_plan(db: AsyncSession, ctx: OrgContext, plan_id: uuid.UUID) -> InfraPlan:
    plan = (
        await db.execute(
            select(InfraPlan).where(InfraPlan.org_id == ctx.org_id, InfraPlan.id == plan_id)
        )
    ).scalar_one_or_none()
    if plan is None:
        raise NotFoundError("Plan not found.")
    if _expired(plan):
        plan.status, plan.finished_at = "expired", utcnow()
        await db.flush()
    return plan


# --- reads --------------------------------------------------------------------------------


async def list_stacks(
    db: AsyncSession, ctx: OrgContext, *, connection_id: uuid.UUID | None
) -> list[StackOut]:
    stmt = select(InfraStack).where(InfraStack.org_id == ctx.org_id)
    if connection_id is not None:
        stmt = stmt.where(InfraStack.connection_id == connection_id)
    stacks = list((await db.execute(stmt.order_by(InfraStack.id))).scalars().all())
    open_ids = await _open_plan_ids(db, [s.id for s in stacks])
    return [_stack_out(s, open_ids.get(s.id)) for s in stacks]


async def get_stack(db: AsyncSession, ctx: OrgContext, stack_id: uuid.UUID) -> StackOut:
    stack = await _get_stack(db, ctx, stack_id)
    return _stack_out(stack, (await _open_plan_ids(db, [stack.id])).get(stack.id))


async def list_plans(
    db: AsyncSession, ctx: OrgContext, stack_id: uuid.UUID, *, limit: int, cursor: uuid.UUID | None
) -> Page[PlanOut]:
    stack = await _get_stack(db, ctx, stack_id)
    stmt = select(InfraPlan).where(InfraPlan.org_id == ctx.org_id, InfraPlan.stack_id == stack.id)
    rows, nxt = await paginate(
        db, stmt, InfraPlan.id, limit=limit, cursor=cursor, newest_first=True
    )
    items = []
    for row in rows:
        if _expired(row):
            row.status, row.finished_at = "expired", utcnow()
        items.append(await _plan_out(db, ctx, row))
    await db.commit()
    return Page[PlanOut](items=items, next_cursor=nxt)


async def get_plan(db: AsyncSession, ctx: OrgContext, plan_id: uuid.UUID) -> PlanOut:
    plan = await _get_plan(db, ctx, plan_id)
    out = await _plan_out(db, ctx, plan)
    await db.commit()
    return out


async def plan_log(
    db: AsyncSession, ctx: OrgContext, plan_id: uuid.UUID, store: LocalArtifactStore
) -> PlanLogOut:
    plan = await _get_plan(db, ctx, plan_id)
    path = anyio.Path(store.path_for(log_key(plan.org_id, plan.id)))
    content = (await path.read_bytes()).decode(errors="replace") if await path.exists() else ""
    return PlanLogOut(content=content, complete=plan.status not in OPEN_PLAN_STATUSES)


# --- writes -------------------------------------------------------------------------------


async def _start(
    db: AsyncSession, ctx: OrgContext, plan: InfraPlan, workflow: str, temporal: TemporalConnection
) -> None:
    client = await temporal.client()
    try:
        await client.start_workflow(
            workflow,
            PlanRef(str(plan.id), str(plan.org_id)),
            id=plan.workflow_id or f"infra-{plan.id}",
            task_queue=temporal.task_queue,
        )
    except Exception as exc:
        _log.warning("infra_start_failed", error_type=type(exc).__name__)
        await set_tenant(db, ctx.org_id)
        row = await db.get(InfraPlan, plan.id)
        if row is not None and row.status in OPEN_PLAN_STATUSES:
            row.status, row.error = "failed", "The workflow service did not start the run."
            row.finished_at = utcnow()
            await db.commit()
        raise ServiceUnavailableError("The workflow service is unavailable. Try again.") from exc


async def _new_plan(
    db: AsyncSession, ctx: OrgContext, stack: InfraStack, operation: str, spec: dict[str, object],
    *, meta: RequestMeta, temporal: TemporalConnection,
) -> PlanOut:  # fmt: skip
    await temporal.client()  # fail before writing anything if workflows are down
    plan_id = uuid7()
    plan = InfraPlan(
        id=plan_id, org_id=ctx.org_id, stack_id=stack.id, operation=operation, status="planning",
        spec=spec, requested_by_user_id=ctx.principal.user_id, expires_at=utcnow() + PLAN_TTL,
        workflow_id=f"infra-plan-{plan_id}",
    )  # fmt: skip
    db.add(plan)
    try:
        await db.flush()
    except IntegrityError as exc:
        await db.rollback()
        raise ConflictError(
            "This stack already has an open plan. Finish, reject, or discard it first."
        ) from exc
    audit.record(
        db, meta=meta, actor=ctx.principal.actor(), action=f"infra.{operation}_planned",
        org_id=ctx.org_id, target_type="infra_plan", target_id=plan.id,
        metadata={"stack": stack_name(stack), "spec": spec},
    )  # fmt: skip
    out = await _plan_out(db, ctx, plan)
    await db.commit()
    await _start(db, ctx, plan, "PlanInfrastructure", temporal)
    return out


async def request_network_plan(
    db: AsyncSession, ctx: OrgContext, body: NetworkPlanIn, *, meta: RequestMeta,
    temporal: TemporalConnection,
) -> PlanOut:  # fmt: skip
    conn = await providers.connection_for_infra(db, ctx.org_id, body.connection_id)
    stack = (
        await db.execute(
            select(InfraStack).where(
                InfraStack.org_id == ctx.org_id,
                InfraStack.connection_id == conn.id,
                InfraStack.kind == "network",
                InfraStack.region == body.region,
            )
        )
    ).scalar_one_or_none()
    if stack is None:
        stack_id = uuid7()
        stack = InfraStack(
            id=stack_id, org_id=ctx.org_id, connection_id=conn.id, kind="network",
            region=body.region, label=body.region, status="empty", spec={}, outputs={},
            state_key=f"nimbora/{stack_id}/network.tfstate",
        )  # fmt: skip
        db.add(stack)
        try:
            await db.flush()
        except IntegrityError as exc:
            await db.rollback()
            raise ConflictError("Another request is creating this network. Try again.") from exc
    if not body.load_balancer and stack.status == "ready" and await _live_services(db, stack):
        raise ConflictError("Apps run behind this network's load balancer. Destroy them first.")
    spec: dict[str, object] = {"cidr_block": body.cidr_block, "load_balancer": body.load_balancer}
    if (stack.spec or {}).get("https"):
        if not body.load_balancer:
            raise ConflictError("Custom domains use this load balancer. Remove them first.")
        spec["https"] = True  # keep the HTTPS listener custom domains rely on
    return await _new_plan(db, ctx, stack, "apply", spec, meta=meta, temporal=temporal)


async def _live_services(db: AsyncSession, network: InfraStack) -> int:
    return int(
        (
            await db.execute(
                select(func.count())
                .select_from(InfraStack)
                .where(
                    InfraStack.org_id == network.org_id,
                    InfraStack.connection_id == network.connection_id,
                    InfraStack.region == network.region,
                    InfraStack.kind.in_(("service", "postgres")),
                    InfraStack.status.in_(("ready", "failed")),
                )
            )
        ).scalar_one()
    )


async def _network(
    db: AsyncSession, org_id: uuid.UUID, connection_id: uuid.UUID, region: str
) -> InfraStack | None:
    return (
        await db.execute(
            select(InfraStack).where(
                InfraStack.org_id == org_id,
                InfraStack.connection_id == connection_id,
                InfraStack.kind == "network",
                InfraStack.region == region,
            )
        )
    ).scalar_one_or_none()


async def request_service_plan(
    db: AsyncSession, ctx: OrgContext, body: ServicePlanIn, *, meta: RequestMeta,
    temporal: TemporalConnection,
) -> PlanOut:  # fmt: skip
    """Plan the AWS resources that let an environment run on ECS behind the network's ALB."""
    conn = await providers.connection_for_infra(db, ctx.org_id, body.connection_id, apps=True)
    network = await _network(db, ctx.org_id, conn.id, body.region)
    out = network.outputs if network is not None else {}
    if network is None or network.status != "ready" or not out.get("load_balancer_arn"):
        raise ConflictError(
            f"Create a network with a load balancer in {body.region} first (Plan network, with "
            "the load balancer option)."
        )
    project = await projects.get_project(db, ctx, body.project)
    env = await projects.get_environment_row(db, ctx, project, body.environment)
    if await _env_stack(db, ctx.org_id, env.id, "site") is not None:
        raise ConflictError(
            "This environment is hosted as a static site on AWS. Remove that first."
        )
    label = f"{project.slug}-{env.name}"[:80]
    stack = (
        await db.execute(
            select(InfraStack).where(
                InfraStack.org_id == ctx.org_id,
                InfraStack.kind == "service",
                InfraStack.environment_id == env.id,
            )
        )
    ).scalar_one_or_none()
    if stack is not None and (stack.connection_id, stack.region) != (conn.id, body.region):
        if stack.status in ("ready", "failed"):
            raise ConflictError(
                f"This environment already runs in {stack.region} through another connection. "
                "Destroy that first."
            )
        await db.delete(stack)
        await db.flush()
        stack = None
    if stack is None:
        used = set(
            (
                await db.execute(
                    select(InfraStack.listener_port).where(
                        InfraStack.org_id == ctx.org_id,
                        InfraStack.connection_id == conn.id,
                        InfraStack.region == body.region,
                        InfraStack.kind == "service",
                    )
                )
            ).scalars()
        )
        port = next((p for p in LISTENER_PORTS if p not in used), None)
        if port is None:
            raise ConflictError("This load balancer has no free listener ports.")
        stack_id = uuid7()
        stack = InfraStack(
            id=stack_id, org_id=ctx.org_id, connection_id=conn.id, kind="service",
            region=body.region, label=label, environment_id=env.id, listener_port=port,
            status="empty", spec={}, outputs={}, state_key=f"nimbora/{stack_id}/service.tfstate",
        )  # fmt: skip
        db.add(stack)
        try:
            await db.flush()
        except IntegrityError as exc:
            await db.rollback()
            raise ConflictError("Another request is setting this up. Try again.") from exc
    spec = {
        "environment_id": env.id.hex, "label": label, "listener_port": stack.listener_port,
        "vpc_id": out["vpc_id"], "public_subnet_ids": out["public_subnet_ids"],
        "load_balancer_arn": out["load_balancer_arn"],
        "load_balancer_security_group_id": out["load_balancer_security_group_id"],
        "cluster_arn": out["cluster_arn"], "execution_role_arn": conn.execution_role_arn,
        **_domain_settings(stack),
    }  # fmt: skip
    return await _new_plan(db, ctx, stack, "apply", spec, meta=meta, temporal=temporal)


async def aws_target_for(
    db: AsyncSession, org_id: uuid.UUID, environment_id: uuid.UUID
) -> AwsTarget | None:
    """The environment's ECS target if it runs on AWS (a service stack exists), else None.

    Raises ConflictError if the environment is set up for AWS but cannot be deployed to now.
    """
    stack = (
        await db.execute(
            select(InfraStack).where(
                InfraStack.org_id == org_id,
                InfraStack.kind == "service",
                InfraStack.environment_id == environment_id,
                InfraStack.status != "destroyed",
            )
        )
    ).scalar_one_or_none()
    if stack is None:
        return None
    out = stack.outputs or {}
    if stack.status != "ready" or not out.get("service_name"):
        raise ConflictError(
            "This environment's AWS resources are not ready. Finish their plan first."
        )
    network = await _network(db, org_id, stack.connection_id, stack.region)
    dns = (network.outputs or {}).get("load_balancer_dns_name") if network else None
    database = None
    pg = await _env_stack(db, org_id, environment_id, "postgres")
    if pg is not None and pg.status == "ready" and (pg.outputs or {}).get("secret_arn"):
        o = pg.outputs
        database = DatabaseEnv(
            host=str(o["host"]), port=int(o["port"]), name=str(o["database"]),
            username=str(o["username"]), secret_arn=str(o["secret_arn"]),
        )  # fmt: skip
    conn = await providers.connection_for_infra(db, org_id, stack.connection_id, apps=True)
    return AwsTarget(
        connection=conn, region=stack.region, repository_name=str(out["repository_name"]),
        repository_url=str(out["repository_url"]), log_group=str(out["log_group"]),
        cluster_arn=str(stack.spec["cluster_arn"]), service_name=str(out["service_name"]),
        task_family=str(out["task_family"]), target_group_arn=str(out["target_group_arn"]),
        url=f"http://{dns}:{stack.listener_port}/" if dns else "", database=database,
    )  # fmt: skip


async def _env_stack(
    db: AsyncSession, org_id: uuid.UUID, environment_id: uuid.UUID, kind: str
) -> InfraStack | None:
    return (
        await db.execute(
            select(InfraStack).where(
                InfraStack.org_id == org_id,
                InfraStack.kind == kind,
                InfraStack.environment_id == environment_id,
                InfraStack.status != "destroyed",
            )
        )
    ).scalar_one_or_none()


async def has_database(db: AsyncSession, org_id: uuid.UUID, environment_id: uuid.UUID) -> bool:
    """Whether a database stack exists for the environment (planned, ready, or failed)."""
    return await _env_stack(db, org_id, environment_id, "postgres") is not None


async def database_summary(
    db: AsyncSession, org_id: uuid.UUID, environment_id: uuid.UUID
) -> dict[str, object] | None:
    """The environment's database as last applied (None if it has none)."""
    stack = await _env_stack(db, org_id, environment_id, "postgres")
    if stack is None:
        return None
    spec = stack.spec or {}
    return {
        "status": stack.status, "region": stack.region,
        "instance_class": spec.get("instance_class"), "storage_gb": spec.get("storage_gb"),
        "engine_version": spec.get("engine_version"),
    }  # fmt: skip


async def environment_plans(
    db: AsyncSession, org_id: uuid.UUID, environment_id: uuid.UUID, *, limit: int = 10
) -> list[dict[str, object]]:
    """The newest plans of an environment's stacks (read-only; does not commit)."""
    rows = (
        await db.execute(
            select(InfraPlan, InfraStack)
            .join(InfraStack, InfraStack.id == InfraPlan.stack_id)
            .where(InfraPlan.org_id == org_id, InfraStack.environment_id == environment_id)
            .order_by(InfraPlan.id.desc())
            .limit(limit)
        )
    ).all()
    out: list[dict[str, object]] = []
    for plan, stack in rows:
        summary = plan.summary or {}
        out.append({
            "id": str(plan.id), "stack": stack_name(stack), "kind": stack.kind,
            "operation": plan.operation,
            "status": "expired" if _expired(plan) else plan.status,
            "add": summary.get("add"), "change": summary.get("change"),
            "destroy": summary.get("destroy"), "error": plan.error,
            "created_at": plan.created_at.isoformat(),
        })  # fmt: skip
    return out


async def request_postgres_plan(
    db: AsyncSession, ctx: OrgContext, body: PostgresPlanIn, *, meta: RequestMeta,
    temporal: TemporalConnection,
) -> PlanOut:  # fmt: skip
    """Plan a PostgreSQL database for an environment that runs on AWS."""
    project = await projects.get_project(db, ctx, body.project)
    env = await projects.get_environment_row(db, ctx, project, body.environment)
    service = await _env_stack(db, ctx.org_id, env.id, "service")
    if service is None or service.status != "ready":
        raise ConflictError("Run this environment on AWS first; the database lives next to it.")
    conn = await providers.connection_for_infra(db, ctx.org_id, service.connection_id, apps=True)
    if not conn.databases_ready:
        raise ConflictError(
            "This connection's role predates databases. Update the CloudFormation stack with "
            "the current template, then verify the connection again."
        )
    network = await _network(db, ctx.org_id, conn.id, service.region)
    if network is None or network.status != "ready":
        raise ConflictError("The environment's network is not ready.")
    stack = await _env_stack(db, ctx.org_id, env.id, "postgres")
    if stack is None:
        stack_id = uuid7()
        stack = InfraStack(
            id=stack_id, org_id=ctx.org_id, connection_id=conn.id, kind="postgres",
            region=service.region, label=service.label, environment_id=env.id,
            status="empty", spec={}, outputs={}, state_key=f"nimbora/{stack_id}/postgres.tfstate",
        )  # fmt: skip
        db.add(stack)
        try:
            await db.flush()
        except IntegrityError as exc:
            await db.rollback()
            raise ConflictError("Another request is setting this up. Try again.") from exc
    elif stack.status == "ready":
        if int(body.engine_version) < int(stack.spec.get("engine_version", body.engine_version)):
            raise ConflictError("PostgreSQL cannot be downgraded.")
        if body.storage_gb < int(stack.spec.get("storage_gb", 20)):
            raise ConflictError("Database storage can grow but not shrink.")
    spec = {
        "environment_id": env.id.hex, "label": service.label, "vpc_id": network.outputs["vpc_id"],
        "private_subnet_ids": network.outputs["private_subnet_ids"],
        "app_security_group_id": service.outputs["task_security_group_id"],
        "kms_key_id": conn.secrets_key_alias, "instance_class": body.instance_class,
        "storage_gb": body.storage_gb, "engine_version": body.engine_version,
    }  # fmt: skip
    return await _new_plan(db, ctx, stack, "apply", spec, meta=meta, temporal=temporal)


async def environment_target(
    db: AsyncSession, org_id: uuid.UUID, environment_id: uuid.UUID
) -> tuple[str, str | None, uuid.UUID | None]:
    """(kind, region, stack_id) for status pages: "aws" (ECS), "site" (S3 + CloudFront), or
    "local"."""
    for kind, label in (("service", "aws"), ("site", "site")):
        stack = await _env_stack(db, org_id, environment_id, kind)
        if stack is not None:
            return label, stack.region, stack.id
    return "local", None, None


async def site_target_for(
    db: AsyncSession, org_id: uuid.UUID, environment_id: uuid.UUID
) -> SiteTarget | None:
    stack = await _env_stack(db, org_id, environment_id, "site")
    if stack is None:
        return None
    out = stack.outputs or {}
    if stack.status != "ready" or not out.get("distribution_id"):
        raise ConflictError(
            "This environment's site resources are not ready. Finish their plan first."
        )
    conn = await providers.connection_for_infra(db, org_id, stack.connection_id)
    return SiteTarget(
        connection=conn, region=stack.region, bucket=str(out["bucket"]),
        distribution_id=str(out["distribution_id"]), url=f"https://{out['domain_name']}/",
    )  # fmt: skip


async def request_site_plan(
    db: AsyncSession, ctx: OrgContext, body: SitePlanIn, *, meta: RequestMeta,
    temporal: TemporalConnection,
) -> PlanOut:  # fmt: skip
    """Plan S3 + CloudFront for an environment whose builds are static sites."""
    conn = await providers.connection_for_infra(db, ctx.org_id, body.connection_id)
    if not conn.sites_ready:
        raise ConflictError(
            "This connection's role predates static sites. Update the CloudFormation stack with "
            "the current template, then verify the connection again."
        )
    project = await projects.get_project(db, ctx, body.project)
    env = await projects.get_environment_row(db, ctx, project, body.environment)
    if await _env_stack(db, ctx.org_id, env.id, "service") is not None:
        raise ConflictError("This environment runs as an app on AWS. Remove that first.")
    label = f"{project.slug}-{env.name}"[:80]
    stack = await _env_stack(db, ctx.org_id, env.id, "site")
    if stack is not None and stack.connection_id != conn.id:
        if stack.status in ("ready", "failed"):
            raise ConflictError("This site is hosted through another connection. Destroy it first.")
        await db.delete(stack)
        await db.flush()
        stack = None
    if stack is None:
        stack_id = uuid7()
        stack = InfraStack(
            id=stack_id, org_id=ctx.org_id, connection_id=conn.id, kind="site",
            region=conn.default_region, label=label, environment_id=env.id, status="empty",
            spec={}, outputs={}, state_key=f"nimbora/{stack_id}/site.tfstate",
        )  # fmt: skip
        db.add(stack)
        try:
            await db.flush()
        except IntegrityError as exc:
            await db.rollback()
            raise ConflictError("Another request is setting this up. Try again.") from exc
    spec: dict[str, object] = {
        "environment_id": env.id.hex, "label": label, "price_class": body.price_class,
        "bucket_name": templates.site_bucket_name(conn.account_id, env.id),
        **_domain_settings(stack),
    }  # fmt: skip
    return await _new_plan(db, ctx, stack, "apply", spec, meta=meta, temporal=temporal)


# --- custom domains (Phase 5b) ------------------------------------------------------------------

# Stack settings owned by custom domains. Planning a service or site again keeps them, so only a
# domain plan attaches or detaches names.
DOMAIN_KEYS = ("hostnames", "certificate_arn", "https_listener_arn", "rule_priority")


def _domain_settings(stack: InfraStack) -> dict[str, object]:
    return {k: v for k, v in (stack.spec or {}).items() if k in DOMAIN_KEYS}


@dataclass(frozen=True, slots=True)
class DomainTarget:
    """Where an environment's custom domains attach: its ECS service or its static site."""

    kind: str  # "service" | "site"
    stack_id: uuid.UUID
    stack_status: str
    connection: providers.InfraConnection
    certificate_region: str  # CloudFront only accepts certificates from us-east-1
    dns_target: str | None  # what the names' DNS records point at
    hostnames: tuple[str, ...]  # attached now (last applied)
    certificate_arn: str | None  # attached now
    https_ready: bool  # ECS: the network has its HTTPS listener


async def domain_target(
    db: AsyncSession, org_id: uuid.UUID, environment_id: uuid.UUID
) -> DomainTarget | None:
    """None when the environment does not run on AWS."""
    for kind in ("service", "site"):
        stack = await _env_stack(db, org_id, environment_id, kind)
        if stack is None:
            continue
        conn = await providers.connection_for_infra(db, org_id, stack.connection_id)
        applied = stack.spec if stack.status == "ready" else {}
        if kind == "site":
            dns, region, https = (stack.outputs or {}).get("domain_name"), "us-east-1", True
        else:
            network = await _network(db, org_id, stack.connection_id, stack.region)
            out = (network.outputs or {}) if network is not None else {}
            dns, region = out.get("load_balancer_dns_name"), stack.region
            https = bool(out.get("https_listener_arn"))
        return DomainTarget(
            kind=kind, stack_id=stack.id, stack_status=stack.status, connection=conn,
            certificate_region=region, dns_target=str(dns) if dns else None,
            hostnames=tuple(applied.get("hostnames") or ()),
            certificate_arn=applied.get("certificate_arn") or None, https_ready=https,
        )  # fmt: skip
    return None


async def request_domain_plan(
    db: AsyncSession, ctx: OrgContext, environment_id: uuid.UUID, *, hostnames: list[str],
    certificate_arn: str | None, meta: RequestMeta, temporal: TemporalConnection,
) -> tuple[str, PlanOut]:  # fmt: skip
    """Plan attaching exactly ``hostnames`` with ``certificate_arn`` (or detaching all).

    Returns ("network", plan) when the load balancer first needs its HTTPS listener; plan the
    domains again after that one is applied. Otherwise ("service" | "site", plan).
    """
    target = await domain_target(db, ctx.org_id, environment_id)
    if target is None:
        raise ConflictError("Custom domains need the environment to run on AWS.")
    if target.stack_status != "ready":
        raise ConflictError("Finish this environment's AWS resources first.")
    stack = await _get_stack(db, ctx, target.stack_id)
    if target.kind == "service" and not target.https_ready:
        if not hostnames:
            raise ConflictError("Nothing to detach.")
        network = await _network(db, ctx.org_id, stack.connection_id, stack.region)
        if network is None or network.status != "ready":
            raise ConflictError("The network is not ready.")
        return "network", await _new_plan(
            db, ctx, network, "apply", {**network.spec, "https": True}, meta=meta,
            temporal=temporal,
        )  # fmt: skip
    spec: dict[str, object] = {**stack.spec, "hostnames": hostnames, "certificate_arn": ""}
    if hostnames:
        spec["certificate_arn"] = certificate_arn or ""
    if target.kind == "service":
        network = await _network(db, ctx.org_id, stack.connection_id, stack.region)
        listener = (network.outputs or {}).get("https_listener_arn") if network else None
        spec["https_listener_arn"] = str(listener or "")
        spec["rule_priority"] = int(stack.listener_port or LISTENER_PORTS[0]) - 10000
    return target.kind, await _new_plan(db, ctx, stack, "apply", spec, meta=meta, temporal=temporal)


@dataclass(frozen=True, slots=True)
class ObservedTarget:
    """Where an environment on AWS keeps its logs and metrics (Phase 5c)."""

    kind: str  # "service" | "site"
    connection: providers.InfraConnection
    region: str
    log_group: str | None = None
    cluster_arn: str | None = None
    service_name: str | None = None
    target_group_arn: str | None = None
    load_balancer_arn: str | None = None
    distribution_id: str | None = None


async def observed_target(
    db: AsyncSession, org_id: uuid.UUID, environment_id: uuid.UUID
) -> ObservedTarget | None:
    """None when the environment runs locally. ConflictError while its stack is not ready."""
    for kind in ("service", "site"):
        stack = await _env_stack(db, org_id, environment_id, kind)
        if stack is None:
            continue
        out = stack.outputs or {}
        if stack.status != "ready":
            raise ConflictError("This environment's AWS resources are not ready yet.")
        conn = await providers.connection_for_infra(db, org_id, stack.connection_id)
        if kind == "site":
            return ObservedTarget(
                kind="site", connection=conn, region="us-east-1",
                distribution_id=str(out.get("distribution_id") or "") or None,
            )  # fmt: skip
        return ObservedTarget(
            kind="service", connection=conn, region=stack.region,
            log_group=str(out.get("log_group") or "") or None,
            cluster_arn=str(stack.spec.get("cluster_arn") or "") or None,
            service_name=str(out.get("service_name") or "") or None,
            target_group_arn=str(out.get("target_group_arn") or "") or None,
            load_balancer_arn=str(stack.spec.get("load_balancer_arn") or "") or None,
        )  # fmt: skip
    return None


async def stack_index(
    db: AsyncSession, org_id: uuid.UUID, connection_id: uuid.UUID
) -> dict[str, tuple[str, uuid.UUID | None, str]]:
    """Stack ID hex (the nimbora-stack tag) -> (kind, environment ID, name), destroyed ones too:
    they may still have costs from earlier in the month."""
    rows = (
        await db.execute(
            select(InfraStack).where(
                InfraStack.org_id == org_id, InfraStack.connection_id == connection_id
            )
        )
    ).scalars()
    return {s.id.hex: (s.kind, s.environment_id, stack_name(s)) for s in rows}


async def connections_with_stacks(db: AsyncSession, org_id: uuid.UUID) -> list[uuid.UUID]:
    rows = await db.execute(
        select(InfraStack.connection_id).where(InfraStack.org_id == org_id).distinct()
    )
    return list(rows.scalars())


async def plan_state(db: AsyncSession, org_id: uuid.UUID, plan_id: uuid.UUID) -> str | None:
    """A plan's status (for workflows waiting on it), or None if it is gone."""
    plan = (
        await db.execute(
            select(InfraPlan).where(InfraPlan.org_id == org_id, InfraPlan.id == plan_id)
        )
    ).scalar_one_or_none()
    return plan.status if plan is not None else None


async def request_replan(
    db: AsyncSession, ctx: OrgContext, stack_id: uuid.UUID, *, meta: RequestMeta,
    temporal: TemporalConnection,
) -> PlanOut:  # fmt: skip
    """Plan the stack again with its last applied settings (repairs drift, retries failures)."""
    stack = await _get_stack(db, ctx, stack_id)
    if stack.status not in ("ready", "failed") or not stack.spec:
        raise ConflictError("This stack has no applied settings to plan again.")
    await providers.connection_for_infra(
        db, ctx.org_id, stack.connection_id, apps=stack.kind in ("service", "postgres")
    )
    return await _new_plan(db, ctx, stack, "apply", dict(stack.spec), meta=meta, temporal=temporal)


async def request_drift_check(
    db: AsyncSession, ctx: OrgContext, stack_id: uuid.UUID, *, meta: RequestMeta,
    temporal: TemporalConnection,
) -> StackOut:  # fmt: skip
    stack = await _get_stack(db, ctx, stack_id)
    if stack.status not in ("ready", "failed"):
        raise ConflictError("Only stacks with applied resources can drift.")
    client = await temporal.client()
    audit.record(
        db, meta=meta, actor=ctx.principal.actor(), action="infra.drift_check_requested",
        org_id=ctx.org_id, target_type="infra_stack", target_id=stack.id,
    )  # fmt: skip
    out = _stack_out(stack, (await _open_plan_ids(db, [stack.id])).get(stack.id))
    await db.commit()
    try:
        await client.start_workflow(
            "CheckStackDrift",
            StackRef(str(stack.id), str(stack.org_id)),
            id=f"drift-{stack.id}-{uuid7().hex[:8]}",
            task_queue=temporal.task_queue,
        )
    except Exception as exc:
        raise ServiceUnavailableError("The workflow service is unavailable. Try again.") from exc
    return out


async def request_destroy_plan(
    db: AsyncSession, ctx: OrgContext, stack_id: uuid.UUID, body: DestroyPlanIn, *,
    meta: RequestMeta, temporal: TemporalConnection,
) -> PlanOut:  # fmt: skip
    stack = await _get_stack(db, ctx, stack_id)
    if body.confirm != stack_name(stack):
        raise InfraConfirmError(f"Type {stack_name(stack)} to confirm destroying this stack.")
    if stack.status in ("empty", "destroyed"):
        raise ConflictError("Nothing to destroy: this stack has no applied resources.")
    if stack.kind == "network" and await _live_services(db, stack):
        raise ConflictError("Apps still run in this network. Destroy their AWS resources first.")
    if stack.kind == "service" and stack.environment_id is not None:
        pg = await _env_stack(db, ctx.org_id, stack.environment_id, "postgres")
        if pg is not None and pg.status in ("ready", "failed"):
            raise ConflictError("Destroy this environment's database first.")
    await providers.connection_for_infra(db, ctx.org_id, stack.connection_id)
    return await _new_plan(
        db, ctx, stack, "destroy", dict(stack.spec), meta=meta, temporal=temporal
    )


async def decide(
    db: AsyncSession, ctx: OrgContext, plan_id: uuid.UUID, body: DecisionIn, *, approve: bool,
    meta: RequestMeta, temporal: TemporalConnection,
) -> PlanOut:  # fmt: skip
    plan = await _get_plan(db, ctx, plan_id)
    if plan.status == "expired":
        await db.commit()
        raise ConflictError("This plan expired. Plan again.")
    if plan.status != "awaiting_approval":
        raise ConflictError("This plan is not waiting for approval.")
    if not ctx.principal.is_session:
        raise ForbiddenError("Approvals require a signed-in admin or owner.")
    stack = await _get_stack(db, ctx, plan.stack_id)
    self_approved = False
    if plan.requested_by_user_id == ctx.principal.user_id and approve:
        # Two people for every change, unless nobody else could ever approve.
        others = await orgs.count_approvers(db, ctx.org_id, excluding=ctx.principal.user_id)
        if others > 0:
            raise ForbiddenError("You cannot approve your own plan. Ask another admin or owner.")
        if body.confirm != stack_name(stack):
            raise InfraConfirmError(
                f"You are the only admin. Type {stack_name(stack)} to approve your own plan."
            )
        self_approved = True
    if approve:
        await providers.connection_for_infra(
            db, ctx.org_id, stack.connection_id, apps=stack.kind == "service"
        )
        await temporal.client()
    plan.status = "applying" if approve else "rejected"
    plan.decided_by_user_id, plan.decided_at, plan.self_approved = (
        ctx.principal.user_id, utcnow(), self_approved,
    )  # fmt: skip
    if not approve:
        plan.finished_at = utcnow()
    else:
        plan.workflow_id = f"infra-apply-{plan.id}"
    audit.record(
        db, meta=meta, actor=ctx.principal.actor(), org_id=ctx.org_id,
        action="infra.approve" if approve else "infra.reject", target_type="infra_plan",
        target_id=plan.id,
        metadata={
            "stack": stack_name(stack), "operation": plan.operation,
            "self_approved": self_approved,
        },
    )  # fmt: skip
    out = await _plan_out(db, ctx, plan)
    await db.commit()
    if approve:
        await _start(db, ctx, plan, "ApplyInfrastructure", temporal)
    return out


async def discard(
    db: AsyncSession, ctx: OrgContext, plan_id: uuid.UUID, *, meta: RequestMeta
) -> PlanOut:
    plan = await _get_plan(db, ctx, plan_id)
    if plan.status != "awaiting_approval":
        raise ConflictError("Only plans waiting for approval can be discarded.")
    if plan.requested_by_user_id != ctx.principal.user_id:
        raise ForbiddenError(
            "Only the person who requested a plan can discard it. Others can reject it."
        )
    plan.status, plan.finished_at = "discarded", utcnow()
    audit.record(
        db, meta=meta, actor=ctx.principal.actor(), org_id=ctx.org_id, action="infra.discard",
        target_type="infra_plan", target_id=plan.id,
    )  # fmt: skip
    out = await _plan_out(db, ctx, plan)
    await db.commit()
    return out


# --- connection deletion guard ----------------------------------------------------------


async def _on_connection_deleting(db: AsyncSession, payload: events.ConnectionDeleting) -> None:
    live = (
        await db.execute(
            select(func.count())
            .select_from(InfraStack)
            .where(
                InfraStack.org_id == payload.org_id,
                InfraStack.connection_id == payload.connection_id,
                InfraStack.status.in_(("ready", "failed")),
            )
        )
    ).scalar_one()
    if live:
        raise ConflictError(
            "Nimbora still manages infrastructure in this account. Destroy its stacks first."
        )
    # Stacks that never applied anything (or were destroyed) go with the connection.
    for stack in (
        await db.execute(
            select(InfraStack).where(
                InfraStack.org_id == payload.org_id,
                InfraStack.connection_id == payload.connection_id,
            )
        )
    ).scalars():
        await db.delete(stack)
    await db.flush()


async def _on_environments_deleting(db: AsyncSession, payload: events.ResourceDeleting) -> None:
    if not payload.environment_ids:
        return
    stacks = list(
        (
            await db.execute(
                select(InfraStack).where(
                    InfraStack.org_id == payload.org_id,
                    InfraStack.kind.in_(("service", "postgres", "site")),
                    InfraStack.environment_id.in_(payload.environment_ids),
                )
            )
        ).scalars()
    )
    if any(s.status in ("ready", "failed") for s in stacks):
        raise ConflictError(
            "This environment runs on AWS. Destroy its AWS resources (on the connection page) "
            "first."
        )
    for stack in stacks:
        await db.delete(stack)
    await db.flush()


def configure_events() -> None:
    events.subscribe("cloud_connection.deleting", _on_connection_deleting)
    events.subscribe("environment.deleting", _on_environments_deleting)
    events.subscribe("project.deleting", _on_environments_deleting)
