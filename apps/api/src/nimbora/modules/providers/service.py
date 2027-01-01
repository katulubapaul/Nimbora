"""Cloud connections. The API never calls AWS: verification runs on the worker."""

from __future__ import annotations

import secrets
import uuid
from dataclasses import dataclass

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from nimbora.core import events
from nimbora.core.config import Settings
from nimbora.core.deps import RequestMeta, set_tenant
from nimbora.core.errors import ConflictError, NotFoundError, ServiceUnavailableError
from nimbora.core.logging import get_logger
from nimbora.core.pagination import Page, paginate
from nimbora.core.temporal import TemporalConnection
from nimbora.modules.audit import service as audit
from nimbora.modules.orgs.schemas import OrgContext
from nimbora.modules.providers.aws import templates
from nimbora.modules.providers.models import CloudConnection
from nimbora.modules.providers.schemas import (
    CloudStatusOut,
    ConnectionIn,
    ConnectionOut,
    ConnectionUpdate,
    SetupOut,
)
from nimbora.modules.providers.workflow_types import VerifyInput

_log = get_logger("nimbora.providers")


def _out(c: CloudConnection) -> ConnectionOut:
    out = ConnectionOut.model_validate(c)
    out.infra_ready = c.status == "verified" and templates.supports_infra(c.template_version)
    out.apps_ready = c.status == "verified" and templates.supports_ecs(c.template_version)
    out.databases_ready = c.status == "verified" and templates.supports_databases(
        c.template_version
    )
    out.sites_ready = c.status == "verified" and templates.supports_sites(c.template_version)
    return out


@dataclass(frozen=True, slots=True)
class InfraConnection:
    """What the infra module may know about a connection (it never sees the ORM model)."""

    id: uuid.UUID
    org_id: uuid.UUID
    name: str
    role_arn: str
    external_id: str
    account_id: str
    state_bucket: str
    execution_role_arn: str  # ECS task execution role (template 4c+)
    default_region: str
    secrets_key_alias: str  # KMS alias for database passwords (template 4d+)
    databases_ready: bool
    sites_ready: bool = False
    app_secrets_ready: bool = False  # template 5a+: secret variables on ECS
    domains_ready: bool = False  # template 5b+: ACM certificates for custom domains
    metrics_ready: bool = False  # template 5c+: CloudWatch metrics for environment pages
    costs_ready: bool = False  # template 5f+: Cost Explorer


async def connection_for_infra(
    db: AsyncSession, org_id: uuid.UUID, connection_id: uuid.UUID, *, apps: bool = False
) -> InfraConnection:
    """A verified connection whose role can run infrastructure plans (and, with ``apps``,
    deploy apps on ECS), or a clear error."""
    c = (
        await db.execute(
            select(CloudConnection).where(
                CloudConnection.org_id == org_id, CloudConnection.id == connection_id
            )
        )
    ).scalar_one_or_none()
    if c is None:
        raise NotFoundError("Cloud connection not found.")
    if c.status != "verified" or c.role_arn is None or c.account_id is None:
        raise ConflictError("Verify the AWS connection first.")
    if not templates.supports_infra(c.template_version):
        raise ConflictError(
            "This connection's role predates infrastructure support. Update the CloudFormation "
            "stack with the current template, then verify the connection again."
        )
    if apps and not templates.supports_ecs(c.template_version):
        raise ConflictError(
            "This connection's role predates apps on AWS. Update the CloudFormation stack with "
            "the current template, then verify the connection again."
        )
    return InfraConnection(
        id=c.id, org_id=c.org_id, name=c.name, role_arn=c.role_arn, external_id=c.external_id,
        account_id=c.account_id, state_bucket=templates.state_bucket_name(c.account_id, c.id),
        execution_role_arn=templates.execution_role_arn(c.account_id, c.id),
        default_region=c.default_region,
        secrets_key_alias=templates.secrets_key_alias(c.id),
        databases_ready=templates.supports_databases(c.template_version),
        sites_ready=templates.supports_sites(c.template_version),
        app_secrets_ready=templates.supports_app_secrets(c.template_version),
        domains_ready=templates.supports_domains(c.template_version),
        metrics_ready=templates.supports_metrics(c.template_version),
        costs_ready=templates.supports_costs(c.template_version),
    )  # fmt: skip


_NOT_CONFIGURED = (
    "The instance operator has not configured AWS (NIMBORA_AWS_PRINCIPAL_ARN). "
    "See docs/integrations/aws.md."
)


def status(settings: Settings) -> CloudStatusOut:
    if not settings.aws_enabled:
        return CloudStatusOut(aws_enabled=False, reason=_NOT_CONFIGURED)
    return CloudStatusOut(aws_enabled=True, principal_arn=settings.aws_principal_arn)


def _principal(settings: Settings) -> str:
    if settings.aws_principal_arn is None:
        raise ServiceUnavailableError(_NOT_CONFIGURED)
    return settings.aws_principal_arn


async def _get(db: AsyncSession, ctx: OrgContext, connection_id: uuid.UUID) -> CloudConnection:
    row = (
        await db.execute(
            select(CloudConnection).where(
                CloudConnection.org_id == ctx.org_id, CloudConnection.id == connection_id
            )
        )
    ).scalar_one_or_none()
    if row is None:
        raise NotFoundError("Cloud connection not found.")
    return row


def _audit(
    db: AsyncSession, ctx: OrgContext, meta: RequestMeta, action: str, c: CloudConnection,
    **metadata: object,
) -> None:  # fmt: skip
    audit.record(
        db, meta=meta, actor=ctx.principal.actor(), action=action, org_id=ctx.org_id,
        target_type="cloud_connection", target_id=c.id, metadata={"name": c.name, **metadata},
    )  # fmt: skip


async def _flush_unique(db: AsyncSession) -> None:
    try:
        await db.flush()
    except IntegrityError as exc:
        await db.rollback()
        raise ConflictError("A cloud connection with this name already exists.") from exc


async def create(
    db: AsyncSession, ctx: OrgContext, body: ConnectionIn, *, settings: Settings, meta: RequestMeta
) -> ConnectionOut:
    _principal(settings)
    c = CloudConnection(
        org_id=ctx.org_id,
        name=body.name,
        provider="aws",
        external_id=f"nimbora-{secrets.token_hex(16)}",
        default_region=body.default_region,
        status="pending",
        created_by_user_id=ctx.principal.user_id,
    )
    db.add(c)
    await _flush_unique(db)
    _audit(db, ctx, meta, "cloud_connection.create", c)
    out = _out(c)
    await db.commit()
    return out


async def list_connections(
    db: AsyncSession, ctx: OrgContext, *, limit: int, cursor: uuid.UUID | None
) -> Page[ConnectionOut]:
    stmt = select(CloudConnection).where(CloudConnection.org_id == ctx.org_id)
    rows, nxt = await paginate(db, stmt, CloudConnection.id, limit=limit, cursor=cursor)
    return Page[ConnectionOut](items=[_out(r) for r in rows], next_cursor=nxt)


async def get(db: AsyncSession, ctx: OrgContext, connection_id: uuid.UUID) -> ConnectionOut:
    return _out(await _get(db, ctx, connection_id))


async def update(
    db: AsyncSession, ctx: OrgContext, connection_id: uuid.UUID, body: ConnectionUpdate, *,
    meta: RequestMeta,
) -> ConnectionOut:  # fmt: skip
    c = await _get(db, ctx, connection_id)
    changed: list[str] = []
    if body.name is not None and body.name != c.name:
        c.name = body.name
        changed.append("name")
    if body.default_region is not None and body.default_region != c.default_region:
        c.default_region = body.default_region
        changed.append("default_region")
    if body.role_arn is not None and body.role_arn != c.role_arn:
        # A different role must be verified again before anything uses it.
        c.role_arn = body.role_arn
        c.account_id = templates.account_of(body.role_arn)
        c.status, c.last_error, c.verified_at = "pending", None, None
        c.template_version = None
        changed.append("role_arn")
    if changed:
        await _flush_unique(db)
        _audit(db, ctx, meta, "cloud_connection.update", c, changed=changed)
    out = _out(c)
    await db.commit()
    return out


async def delete(
    db: AsyncSession, ctx: OrgContext, connection_id: uuid.UUID, *, meta: RequestMeta
) -> None:
    c = await _get(db, ctx, connection_id)
    # Higher modules (infra) refuse while Nimbora still manages resources in this account.
    await events.emit("cloud_connection.deleting", db, events.ConnectionDeleting(ctx.org_id, c.id))
    _audit(db, ctx, meta, "cloud_connection.delete", c, account_id=c.account_id)
    await db.delete(c)
    await db.commit()


def setup(c: ConnectionOut, settings: Settings) -> SetupOut:
    principal = _principal(settings)
    return SetupOut(
        state_bucket=templates.state_bucket_name(c.account_id, c.id) if c.account_id else None,
        principal_arn=principal,
        external_id=c.external_id,
        role_name=templates.role_name(c.id),
        stack_name=templates.stack_name(c.id),
        template_version=templates.TEMPLATE_VERSION,
        trust_policy=templates.trust_policy(principal, c.external_id),
        template=templates.cloudformation_template(principal, c.external_id, c.id),
        commands=templates.deploy_commands(c.id, c.default_region),
    )


async def request_verify(
    db: AsyncSession, ctx: OrgContext, connection_id: uuid.UUID, *, settings: Settings,
    temporal: TemporalConnection, meta: RequestMeta,
) -> ConnectionOut:  # fmt: skip
    _principal(settings)
    c = await _get(db, ctx, connection_id)
    if c.role_arn is None:
        raise ConflictError("Add the role ARN from your AWS account first.")
    if c.status == "verifying":
        raise ConflictError("A verification is already running.")
    client = await temporal.client()  # fail before changing anything if workflows are down
    c.status, c.last_error = "verifying", None
    c.workflow_id = f"verify-cloud-{c.id}-{secrets.token_hex(4)}"
    _audit(db, ctx, meta, "cloud_connection.verify", c, role_arn=c.role_arn)
    inp = VerifyInput(str(c.id), str(c.org_id), c.role_arn)
    out = _out(c)
    await db.commit()
    try:
        await client.start_workflow(
            "VerifyCloudConnection", inp, id=c.workflow_id, task_queue=temporal.task_queue
        )
    except Exception as exc:
        _log.warning("verify_start_failed", error_type=type(exc).__name__)
        await set_tenant(db, ctx.org_id)
        row = await _get(db, ctx, connection_id)
        row.status, row.last_error = "failed", "The workflow service did not start verification."
        await db.commit()
        raise ServiceUnavailableError("The workflow service is unavailable. Try again.") from exc
    return out
