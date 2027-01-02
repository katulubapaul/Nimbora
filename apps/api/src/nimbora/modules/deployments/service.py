"""Releases, deployments, approvals, environment status (API side)."""

from __future__ import annotations

import uuid

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from nimbora.core import events
from nimbora.core.config import Settings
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
from nimbora.modules.builds import service as builds
from nimbora.modules.deployments.models import Deployment, EnvironmentRuntime, Release
from nimbora.modules.deployments.schemas import DeploymentOut, EnvironmentStatusOut, ReleaseOut
from nimbora.modules.deployments.workflow_types import DeployInput, TeardownInput
from nimbora.modules.infra import service as infra
from nimbora.modules.orgs.permissions import Permission
from nimbora.modules.orgs.schemas import OrgContext
from nimbora.modules.projects import service as projects
from nimbora.modules.scans import service as scans

_log = get_logger("nimbora.deployments")
ACTIVE = ("pending_approval", "queued", "running")
IN_FLIGHT = ("queued", "running")


class DeploymentsNotConfiguredError(NimboraError):
    status_code = 503
    code = "not-configured"
    title = "Deployments not configured"


def enabled(settings: Settings) -> tuple[bool, str | None]:
    if settings.deploy_agent_url and settings.deploy_agent_token:
        return True, None
    return (
        False,
        "The instance operator has not configured a deploy agent (NIMBORA_DEPLOY_AGENT_URL).",
    )


def hostname(settings: Settings, org_slug: str, project_slug: str, env_name: str) -> str:
    return f"{env_name}.{project_slug}.{org_slug}.{settings.apps_domain}"


def url_for(settings: Settings, host: str) -> str:
    default = {"http": 80, "https": 443}[settings.apps_url_scheme]
    port = "" if settings.apps_url_port in (None, default) else f":{settings.apps_url_port}"
    return f"{settings.apps_url_scheme}://{host}{port}/"


async def _out(db: AsyncSession, d: Deployment) -> DeploymentOut:
    release = await db.get(Release, d.release_id)
    return DeploymentOut.model_validate(
        {
            **{k: getattr(d, k) for k in DeploymentOut.model_fields if k != "release_version"},
            "release_version": release.version if release else 0,
        }
    )


async def _env(db: AsyncSession, ctx: OrgContext, project_slug: str, env_name: str):  # type: ignore[no-untyped-def]
    project = await projects.get_project(db, ctx, project_slug)
    env = await projects.get_environment_row(db, ctx, project, env_name)
    return project, env


async def environment_status(
    db: AsyncSession, ctx: OrgContext, *, project_slug: str, env_name: str, settings: Settings
) -> EnvironmentStatusOut:
    project, env = await _env(db, ctx, project_slug, env_name)
    runtime = await db.get(EnvironmentRuntime, env.id)
    live = (
        await db.get(Release, runtime.live_release_id)
        if runtime and runtime.live_release_id
        else None
    )
    last = (
        await db.execute(
            select(Deployment)
            .where(Deployment.org_id == ctx.org_id, Deployment.environment_id == env.id)
            .order_by(Deployment.id.desc())
            .limit(1)
        )
    ).scalar_one_or_none()
    kind, region, stack_id = await infra.environment_target(db, ctx.org_id, env.id)
    if kind in ("aws", "site"):
        try:
            target = (
                await infra.aws_target_for(db, ctx.org_id, env.id)
                if kind == "aws"
                else await infra.site_target_for(db, ctx.org_id, env.id)
            )
            ok, reason, url = True, None, target.url if target else ""
        except NimboraError as exc:
            ok, reason, url = False, str(exc), ""
    else:
        ok, reason = enabled(settings)
        url = url_for(settings, hostname(settings, ctx.org_slug, project.slug, env.name))
    return EnvironmentStatusOut(
        environment_id=env.id,
        url=url,
        target=kind,  # type: ignore[arg-type]
        target_region=region,
        target_stack_id=stack_id,
        live_release=ReleaseOut.model_validate(live) if live else None,
        last_deployment=await _out(db, last) if last else None,
        deployments_enabled=ok,
        reason=reason,
    )


async def live_container(
    db: AsyncSession, org_id: uuid.UUID, environment_id: uuid.UUID
) -> str | None:
    """The container serving a local environment now (None if nothing is deployed)."""
    rt = await db.get(EnvironmentRuntime, environment_id)
    if rt is None or rt.org_id != org_id or not rt.container:
        return None
    return rt.container


async def failure_context(
    db: AsyncSession, org_id: uuid.UUID, deployment_id: uuid.UUID
) -> tuple[uuid.UUID, uuid.UUID, str, str, uuid.UUID | None] | None:
    """(project ID, environment ID, status, error, build ID) of a deployment."""
    d = (
        await db.execute(
            select(Deployment).where(Deployment.org_id == org_id, Deployment.id == deployment_id)
        )
    ).scalar_one_or_none()
    if d is None:
        return None
    release = await db.get(Release, d.release_id)
    return (
        d.project_id, d.environment_id, d.status, d.error or "",
        release.build_id if release else None,
    )  # fmt: skip


async def live_build_id(
    db: AsyncSession, org_id: uuid.UUID, environment_id: uuid.UUID
) -> uuid.UUID | None:
    rt = await db.get(EnvironmentRuntime, environment_id)
    if rt is None or rt.org_id != org_id or rt.live_release_id is None:
        return None
    release = await db.get(Release, rt.live_release_id)
    return release.build_id if release else None


async def has_live_release(db: AsyncSession, org_id: uuid.UUID, environment_id: uuid.UUID) -> bool:
    rt = await db.get(EnvironmentRuntime, environment_id)
    return rt is not None and rt.org_id == org_id and rt.live_release_id is not None


async def release_by_version(
    db: AsyncSession, org_id: uuid.UUID, environment_id: uuid.UUID, version: int
) -> ReleaseOut | None:
    row = (
        await db.execute(
            select(Release).where(
                Release.org_id == org_id,
                Release.environment_id == environment_id,
                Release.version == version,
            )
        )
    ).scalar_one_or_none()
    return ReleaseOut.model_validate(row) if row else None


async def list_releases(
    db: AsyncSession,
    ctx: OrgContext,
    *,
    project_slug: str,
    env_name: str,
    limit: int,
    cursor: uuid.UUID | None,
) -> Page[ReleaseOut]:
    _, env = await _env(db, ctx, project_slug, env_name)
    stmt = select(Release).where(Release.org_id == ctx.org_id, Release.environment_id == env.id)
    rows, nxt = await paginate(db, stmt, Release.id, limit=limit, cursor=cursor, newest_first=True)
    return Page[ReleaseOut](items=[ReleaseOut.model_validate(r) for r in rows], next_cursor=nxt)


async def list_deployments(
    db: AsyncSession,
    ctx: OrgContext,
    *,
    project_slug: str,
    env_name: str,
    limit: int,
    cursor: uuid.UUID | None,
) -> Page[DeploymentOut]:
    _, env = await _env(db, ctx, project_slug, env_name)
    stmt = select(Deployment).where(
        Deployment.org_id == ctx.org_id, Deployment.environment_id == env.id
    )
    rows, nxt = await paginate(
        db, stmt, Deployment.id, limit=limit, cursor=cursor, newest_first=True
    )
    return Page[DeploymentOut](items=[await _out(db, r) for r in rows], next_cursor=nxt)


async def _start(db: AsyncSession, d: Deployment, temporal: TemporalConnection) -> None:
    client = await temporal.client()
    try:
        await client.start_workflow(
            "DeployRelease",
            DeployInput(str(d.id), str(d.org_id)),
            id=d.workflow_id or f"deploy-{d.id}",
            task_queue=temporal.task_queue,
        )
    except Exception as exc:
        _log.warning("deploy_start_failed", error_type=type(exc).__name__)
        await set_tenant(db, d.org_id)
        row = await db.get(Deployment, d.id)
        if row is not None:
            row.status = "failed"
            row.error = "The workflow service did not accept the deployment. Try again shortly."
            await db.commit()
        raise ServiceUnavailableError(
            "The workflow service is unavailable. Try again shortly."
        ) from exc


class VulnerableReleaseError(ConflictError):
    code = "vulnerable-release"


async def _check_scan(
    db: AsyncSession, ctx: OrgContext, *, block: bool, build_id: uuid.UUID | None,
    digest: str, settings: Settings,
) -> None:  # fmt: skip
    """Environments that block critical vulnerabilities only take cleanly scanned releases."""
    if not block:
        return
    scan = (
        await scans.latest(db, ctx.org_id, build_id=build_id)
        if build_id
        else await scans.latest(db, ctx.org_id, image_digest=digest)
    )
    problem = scans.gate_problem(scan, settings)
    if problem:
        raise VulnerableReleaseError(problem)


async def request_deployment(
    db: AsyncSession,
    ctx: OrgContext,
    *,
    project_slug: str,
    env_name: str,
    build_id: uuid.UUID | None,
    release_id: uuid.UUID | None,
    settings: Settings,
    temporal: TemporalConnection,
    meta: RequestMeta,
) -> DeploymentOut:
    project, env = await _env(db, ctx, project_slug, env_name)
    # AWS environments deploy through the worker's AWS session; local ones need the agent.
    if (
        await infra.aws_target_for(db, ctx.org_id, env.id) is None
        and await infra.site_target_for(db, ctx.org_id, env.id) is None
    ):
        ok, reason = enabled(settings)
        if not ok:
            raise DeploymentsNotConfiguredError(reason)
    await temporal.client()  # fail early if workflows are down

    # Serialize deployments per environment.
    await projects.lock_environment(db, ctx, env.id)
    busy = await db.execute(
        select(func.count()).where(
            Deployment.org_id == ctx.org_id,
            Deployment.environment_id == env.id,
            Deployment.status.in_(ACTIVE),
        )
    )
    if int(busy.scalar_one()) > 0:
        raise ConflictError("Another deployment for this environment is pending or in progress.")

    if build_id is not None:
        build = await builds.get_succeeded_build(db, ctx.org_id, project.id, build_id)
        if build is None:
            raise NotFoundError("No succeeded build with that ID in this project.")
        await _check_scan(
            db, ctx, block=env.block_critical, build_id=build.id,
            digest=build.image_digest or "", settings=settings,
        )  # fmt: skip
        version = (
            int(
                (
                    await db.execute(
                        select(func.coalesce(func.max(Release.version), 0)).where(
                            Release.environment_id == env.id
                        )
                    )
                ).scalar_one()
            )
            + 1
        )
        release = Release(
            org_id=ctx.org_id,
            project_id=project.id,
            environment_id=env.id,
            version=version,
            build_id=build.id,
            image_ref=build.image_ref,
            image_digest=build.image_digest or "",
            port=_port_for(build.spec),
            commit_sha=build.commit_sha,
            created_by_user_id=ctx.principal.user_id,
        )
        db.add(release)
        await db.flush()
        kind = "deploy"
    else:
        found = (
            await db.execute(
                select(Release).where(
                    Release.org_id == ctx.org_id,
                    Release.environment_id == env.id,
                    Release.id == release_id,
                )
            )
        ).scalar_one_or_none()
        if found is None:
            raise NotFoundError("No release with that ID in this environment.")
        release = found
        await _check_scan(
            db, ctx, block=env.block_critical, build_id=release.build_id,
            digest=release.image_digest, settings=settings,
        )  # fmt: skip
        kind = "rollback"

    deployment_id = uuid7()
    d = Deployment(
        id=deployment_id,
        org_id=ctx.org_id,
        project_id=project.id,
        environment_id=env.id,
        release_id=release.id,
        kind=kind,
        status="pending_approval" if env.protected else "queued",
        workflow_id=f"deploy-{deployment_id}",
        requested_by_user_id=ctx.principal.user_id,
    )
    db.add(d)
    await db.flush()
    audit.record(
        db,
        meta=meta,
        actor=ctx.principal.actor(),
        action=f"deployment.{kind}",
        org_id=ctx.org_id,
        target_type="deployment",
        target_id=d.id,
        metadata={"environment": env.name, "release": release.version, "protected": env.protected},
    )
    out = await _out(db, d)
    await db.commit()
    if not env.protected:
        await _start(db, d, temporal)
    return out


def _port_for(spec: dict[str, object]) -> int:
    runtime, port = spec.get("runtime"), spec.get("port")
    if runtime == "static" or (
        runtime == "node" and spec.get("output_directory") and not spec.get("start_command")
    ):
        return 8080
    if isinstance(port, int):
        return port
    return {"node": 3000, "python": 8000, "go": 8080}.get(str(runtime), 8080)


async def _get(
    db: AsyncSession, ctx: OrgContext, project_slug: str, env_name: str, deployment_id: uuid.UUID
) -> Deployment:
    _, env = await _env(db, ctx, project_slug, env_name)
    d = (
        await db.execute(
            select(Deployment).where(
                Deployment.org_id == ctx.org_id,
                Deployment.environment_id == env.id,
                Deployment.id == deployment_id,
            )
        )
    ).scalar_one_or_none()
    if d is None:
        raise NotFoundError("Deployment not found.")
    return d


async def get_deployment(
    db: AsyncSession, ctx: OrgContext, *, project_slug: str, env_name: str, deployment_id: uuid.UUID
) -> DeploymentOut:
    return await _out(db, await _get(db, ctx, project_slug, env_name, deployment_id))


async def decide(
    db: AsyncSession,
    ctx: OrgContext,
    *,
    project_slug: str,
    env_name: str,
    deployment_id: uuid.UUID,
    approve: bool,
    temporal: TemporalConnection,
    meta: RequestMeta,
    settings: Settings | None = None,
) -> DeploymentOut:
    d = await _get(db, ctx, project_slug, env_name, deployment_id)
    if d.status != "pending_approval":
        raise ConflictError("This deployment is not waiting for approval.")
    if not ctx.principal.is_session or not ctx.can(Permission.DEPLOYMENT_APPROVE):
        raise ForbiddenError("Approvals require a signed-in admin or owner.")
    if d.requested_by_user_id == ctx.principal.user_id:
        raise ForbiddenError("You cannot approve or reject your own deployment. Ask another admin.")
    if approve and settings is not None:  # a rescan may have found something since the request
        _, env = await _env(db, ctx, project_slug, env_name)
        release = await db.get(Release, d.release_id)
        if release is not None:
            await _check_scan(
                db, ctx, block=env.block_critical, build_id=release.build_id,
                digest=release.image_digest, settings=settings,
            )  # fmt: skip
    d.status = "queued" if approve else "rejected"
    d.decided_by_user_id = ctx.principal.user_id
    d.decided_at = utcnow()
    if not approve:
        d.finished_at = utcnow()
    audit.record(
        db,
        meta=meta,
        actor=ctx.principal.actor(),
        org_id=ctx.org_id,
        action="deployment.approve" if approve else "deployment.reject",
        target_type="deployment",
        target_id=d.id,
    )
    await db.flush()
    out = await _out(db, d)
    await db.commit()
    if approve:
        await _start(db, d, temporal)
    return out


# --- teardown on environment/project deletion ------------------------------------------------

_temporal_for_events: TemporalConnection | None = None
_settings_for_events: Settings | None = None


def configure_events(settings: Settings, temporal: TemporalConnection) -> None:
    """Called at startup: environment deletions then start teardown workflows."""
    global _temporal_for_events, _settings_for_events
    _temporal_for_events, _settings_for_events = temporal, settings
    events.subscribe("environment.deleting", _on_deleting)
    events.subscribe("project.deleting", _on_deleting)


async def _on_deleting(db: AsyncSession, payload: events.ResourceDeleting) -> None:
    if not payload.environment_ids or _settings_for_events is None or _temporal_for_events is None:
        return
    if not enabled(_settings_for_events)[0]:
        return
    deployed = (
        (
            await db.execute(
                select(EnvironmentRuntime.environment_id).where(
                    EnvironmentRuntime.org_id == payload.org_id,
                    EnvironmentRuntime.environment_id.in_(payload.environment_ids),
                )
            )
        )
        .scalars()
        .all()
    )
    has_deployments = (
        await db.execute(
            select(func.count()).where(
                Deployment.org_id == payload.org_id,
                Deployment.environment_id.in_(payload.environment_ids),
            )
        )
    ).scalar_one()
    if not deployed and not has_deployments:
        return
    client = await _temporal_for_events.client()
    await client.start_workflow(
        "TeardownEnvironments",
        TeardownInput(str(payload.org_id), [str(e) for e in payload.environment_ids]),
        id=f"teardown-{uuid7()}",
        task_queue=_temporal_for_events.task_queue,
    )
