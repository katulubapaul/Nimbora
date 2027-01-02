"""Starting, listing, cancelling builds, and reading their logs (API side)."""

from __future__ import annotations

import uuid

import anyio
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from nimbora.core.artifacts import LocalArtifactStore
from nimbora.core.config import Settings
from nimbora.core.deps import RequestMeta, set_tenant
from nimbora.core.errors import NimboraError, NotFoundError, ServiceUnavailableError
from nimbora.core.ids import uuid7
from nimbora.core.logging import get_logger
from nimbora.core.pagination import Page, paginate
from nimbora.core.temporal import TemporalConnection
from nimbora.modules.audit import service as audit
from nimbora.modules.audit.schemas import Actor
from nimbora.modules.builds.buildkit import image_name
from nimbora.modules.builds.models import Build
from nimbora.modules.builds.schemas import BuildLogOut, BuildOut, BuildsStatusOut
from nimbora.modules.builds.workflow_types import WORKFLOW_NAME, BuildInput
from nimbora.modules.detection import service as detection
from nimbora.modules.orgs import service as orgs
from nimbora.modules.orgs.schemas import OrgContext
from nimbora.modules.projects import service as projects
from nimbora.modules.sources import service as sources

_log = get_logger("nimbora.builds")
LOG_PAGE_BYTES = 256 * 1024
ACTIVE = ("queued", "running")


class BuildsNotConfiguredError(NimboraError):
    status_code = 503
    code = "not-configured"
    title = "Builds not configured"


class NotReadyError(NimboraError):
    status_code = 409
    code = "not-ready"
    title = "Not ready to build"


class TooManyBuildsError(NimboraError):
    status_code = 429
    code = "rate-limited"
    title = "Too many builds"


def status(settings: Settings) -> BuildsStatusOut:
    if settings.buildkit_addr:
        return BuildsStatusOut(enabled=True)
    return BuildsStatusOut(
        enabled=False,
        reason="The instance operator has not configured a build service (NIMBORA_BUILDKIT_ADDR).",
    )


def log_key(org_id: uuid.UUID, build_id: uuid.UUID) -> str:
    return f"orgs/{org_id}/builds/{build_id}.log"


async def _create_build(
    db: AsyncSession,
    *,
    org_id: uuid.UUID,
    project_id: uuid.UUID,
    trigger: str,
    commit_sha: str | None,
    actor: Actor,
    created_by_user_id: uuid.UUID | None,
    settings: Settings,
    temporal: TemporalConnection,
    meta: RequestMeta,
) -> Build:
    if not settings.buildkit_addr:
        raise BuildsNotConfiguredError(status(settings).reason)
    confirmed = await detection.latest_confirmed(db, org_id, project_id)
    if confirmed is None:
        raise NotReadyError("Analyze the source and confirm its settings before building.")
    spec, detection_id = confirmed
    source = await sources.source_by_project(db, org_id, project_id)
    if source is None:
        raise NotReadyError("Connect a repository or upload an archive first.")
    snapshot_id = None
    if source.kind == "upload":
        snap = await sources.latest_snapshot(db, org_id, project_id)
        if snap is None or snap.kind != "upload":
            raise NotReadyError("Upload an archive first.")
        snapshot_id = snap.id
    client = await temporal.client()

    # Serialize per-org concurrency checks.
    await orgs.lock_org(db, org_id)
    active = await db.execute(
        select(func.count()).where(Build.org_id == org_id, Build.status.in_(ACTIVE))
    )
    if int(active.scalar_one()) >= settings.builds_per_org_limit:
        raise TooManyBuildsError(
            f"This organization already has {settings.builds_per_org_limit} builds in progress."
        )

    build_id = uuid7()
    workflow_id = f"build-{build_id}"
    build = Build(
        id=build_id,
        org_id=org_id,
        project_id=project_id,
        detection_id=detection_id,
        snapshot_id=snapshot_id,
        status="queued",
        trigger=trigger,
        ref=commit_sha or source.branch,
        commit_sha=commit_sha,
        root_directory=source.root_directory,
        spec=spec,
        image_ref=image_name(settings, str(org_id), str(project_id), str(build_id)),
        workflow_id=workflow_id,
        log_key=log_key(org_id, build_id),
        created_by_user_id=created_by_user_id,
    )
    db.add(build)
    await db.flush()
    audit.record(
        db, meta=meta, actor=actor, action="build.start", org_id=org_id,
        target_type="build", target_id=build.id, metadata={"trigger": trigger, "ref": build.ref},
    )  # fmt: skip
    await db.commit()

    try:
        await client.start_workflow(
            WORKFLOW_NAME,
            BuildInput(str(build_id), str(org_id), settings.build_timeout_seconds),
            id=workflow_id,
            task_queue=temporal.task_queue,
        )
    except Exception as exc:
        _log.warning("build_start_failed", error_type=type(exc).__name__)
        await set_tenant(db, org_id)
        row = await db.get(Build, build_id)
        if row is not None:
            row.status = "failed"
            row.error = "The workflow service did not accept the build. Try again shortly."
            await db.commit()
        raise ServiceUnavailableError(
            "The workflow service is unavailable. Try again shortly."
        ) from exc
    return build


async def start_build(
    db: AsyncSession,
    ctx: OrgContext,
    *,
    project_slug: str,
    settings: Settings,
    temporal: TemporalConnection,
    meta: RequestMeta,
) -> BuildOut:
    project = await projects.get_project(db, ctx, project_slug)
    build = await _create_build(
        db,
        org_id=ctx.org_id,
        project_id=project.id,
        trigger="manual",
        commit_sha=None,
        actor=ctx.principal.actor(),
        created_by_user_id=ctx.principal.user_id,
        settings=settings,
        temporal=temporal,
        meta=meta,
    )
    return BuildOut.model_validate(build)


async def start_push_builds(
    db: AsyncSession,
    pushes: list[sources.PushEvent],
    *,
    settings: Settings,
    temporal: TemporalConnection,
    meta: RequestMeta,
) -> int:
    """Start a build for each pushed project that is ready. Problems are logged, not raised."""
    started = 0
    for push in pushes:
        await set_tenant(db, push.org_id)
        if await detection.latest_confirmed(db, push.org_id, push.project_id) is None:
            continue
        try:
            await _create_build(
                db,
                org_id=push.org_id,
                project_id=push.project_id,
                trigger="push",
                commit_sha=push.commit_sha,
                actor=Actor(type="system"),
                created_by_user_id=None,
                settings=settings,
                temporal=temporal,
                meta=meta,
            )
            started += 1
        except NimboraError as exc:
            await db.rollback()
            _log.info("push_build_skipped", project_id=str(push.project_id), reason=exc.code)
    return started


async def get_succeeded_build(
    db: AsyncSession, org_id: uuid.UUID, project_id: uuid.UUID, build_id: uuid.UUID
) -> Build | None:
    return (
        await db.execute(
            select(Build).where(
                Build.org_id == org_id,
                Build.project_id == project_id,
                Build.id == build_id,
                Build.status == "succeeded",
                Build.image_digest.is_not(None),
            )
        )
    ).scalar_one_or_none()


async def scan_target(
    db: AsyncSession, org_id: uuid.UUID, build_id: uuid.UUID
) -> tuple[uuid.UUID, str, str] | None:
    """(project ID, image reference, digest) of a succeeded build, for scanning."""
    b = (
        await db.execute(
            select(Build).where(
                Build.org_id == org_id,
                Build.id == build_id,
                Build.status == "succeeded",
                Build.image_digest.is_not(None),
            )
        )
    ).scalar_one_or_none()
    return (b.project_id, b.image_ref, b.image_digest or "") if b else None


async def failure_context(
    db: AsyncSession, org_id: uuid.UUID, build_id: uuid.UUID
) -> tuple[uuid.UUID, str, str, dict[str, object], str] | None:
    """(project ID, status, error, settings, log key) of a build, for explanations."""
    b = (
        await db.execute(select(Build).where(Build.org_id == org_id, Build.id == build_id))
    ).scalar_one_or_none()
    if b is None:
        return None
    return b.project_id, b.status, b.error or "", dict(b.spec or {}), b.log_key


async def log_tail(
    db: AsyncSession,
    org_id: uuid.UUID,
    build_id: uuid.UUID,
    store: LocalArtifactStore,
    max_chars: int,
) -> tuple[uuid.UUID, str, str | None, str] | None:
    """(project ID, status, error, last ``max_chars`` of the log) of a build, or None."""
    build = (
        await db.execute(select(Build).where(Build.org_id == org_id, Build.id == build_id))
    ).scalar_one_or_none()
    if build is None:
        return None
    path = anyio.Path(store.path_for(build.log_key))
    text = ""
    if await path.exists():
        size = (await path.stat()).st_size
        async with await anyio.open_file(path, "rb") as f:
            await f.seek(max(0, size - max_chars * 2))
            text = (await f.read()).decode("utf-8", errors="replace")[-max_chars:]
    return build.project_id, build.status, build.error, text


def pinned_image(image_ref: str, digest: str) -> str:
    """``registry/repo@sha256:…`` from a build's tagged reference and its digest."""
    head, _, last = image_ref.rpartition("/")
    return f"{head}/{last.split(':', 1)[0]}@{digest}"


async def _get(db: AsyncSession, ctx: OrgContext, project_slug: str, build_id: uuid.UUID) -> Build:
    project = await projects.get_project(db, ctx, project_slug)
    row = (
        await db.execute(
            select(Build).where(
                Build.org_id == ctx.org_id, Build.project_id == project.id, Build.id == build_id
            )
        )
    ).scalar_one_or_none()
    if row is None:
        raise NotFoundError("Build not found.")
    return row


async def get_build(
    db: AsyncSession, ctx: OrgContext, *, project_slug: str, build_id: uuid.UUID
) -> BuildOut:
    return BuildOut.model_validate(await _get(db, ctx, project_slug, build_id))


async def list_builds(
    db: AsyncSession, ctx: OrgContext, *, project_slug: str, limit: int, cursor: uuid.UUID | None
) -> Page[BuildOut]:
    project = await projects.get_project(db, ctx, project_slug)
    stmt = select(Build).where(Build.org_id == ctx.org_id, Build.project_id == project.id)
    rows, next_cursor = await paginate(
        db, stmt, Build.id, limit=limit, cursor=cursor, newest_first=True
    )
    return Page[BuildOut](items=[BuildOut.model_validate(r) for r in rows], next_cursor=next_cursor)


async def read_log(
    db: AsyncSession,
    ctx: OrgContext,
    *,
    project_slug: str,
    build_id: uuid.UUID,
    offset: int,
    store: LocalArtifactStore,
) -> BuildLogOut:
    build = await _get(db, ctx, project_slug, build_id)
    path = anyio.Path(store.path_for(build.log_key))
    data = b""
    if await path.exists():
        async with await anyio.open_file(path, "rb") as f:
            await f.seek(offset)
            data = await f.read(LOG_PAGE_BYTES)
    # Never split a UTF-8 sequence: back off to the last complete character.
    text = data.decode("utf-8", errors="ignore")
    consumed = len(text.encode("utf-8"))
    done = build.status not in ACTIVE
    return BuildLogOut(
        content=text,
        offset=offset,
        next_offset=offset + consumed,
        complete=done and len(data) < LOG_PAGE_BYTES,
    )


async def cancel_build(
    db: AsyncSession,
    ctx: OrgContext,
    *,
    project_slug: str,
    build_id: uuid.UUID,
    temporal: TemporalConnection,
    meta: RequestMeta,
) -> BuildOut:
    build = await _get(db, ctx, project_slug, build_id)
    if build.status not in ACTIVE:
        raise NotReadyError("Only queued or running builds can be canceled.")
    client = await temporal.client()
    await client.get_workflow_handle(build.workflow_id or "").cancel()
    audit.record(
        db, meta=meta, actor=ctx.principal.actor(), action="build.cancel", org_id=ctx.org_id,
        target_type="build", target_id=build.id,
    )  # fmt: skip
    await db.commit()
    return BuildOut.model_validate(build)
