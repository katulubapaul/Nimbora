"""Detection requests, results, and confirmation (API side)."""

from __future__ import annotations

import uuid
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from nimbora.core.db import utcnow
from nimbora.core.deps import RequestMeta, set_tenant
from nimbora.core.errors import ConflictError, NimboraError, NotFoundError, ServiceUnavailableError
from nimbora.core.logging import get_logger
from nimbora.core.pagination import Page, paginate
from nimbora.core.temporal import TemporalConnection
from nimbora.modules.audit import service as audit
from nimbora.modules.detection.models import AppDetection
from nimbora.modules.detection.schemas import DetectionOut
from nimbora.modules.detection.spec import AppSpec, AppSpecFields
from nimbora.modules.detection.workflow_types import DetectionInput
from nimbora.modules.orgs.schemas import OrgContext
from nimbora.modules.projects import service as projects
from nimbora.modules.sources import service as sources
from nimbora.modules.sources.schemas import SnapshotOut

_log = get_logger("nimbora.detection")
WORKFLOW_NAME = "DetectApplication"


class NoSourceError(NimboraError):
    status_code = 409
    code = "no-source"
    title = "No source"


async def _out(db: AsyncSession, row: AppDetection) -> DetectionOut:
    snap = (
        await sources.snapshot_by_id(db, row.org_id, row.snapshot_id) if row.snapshot_id else None
    )
    return DetectionOut(
        id=row.id,
        status=row.status,  # type: ignore[arg-type]
        requested_ref=row.requested_ref,
        root_directory=row.root_directory,
        snapshot=SnapshotOut.model_validate(snap) if snap else None,
        detector_version=row.detector_version,
        result=AppSpec.model_validate(row.result) if row.result else None,
        error=row.error,
        confirmed_spec=AppSpecFields.model_validate(row.confirmed_spec)
        if row.confirmed_spec
        else None,
        confirmed_at=row.confirmed_at,
        confirmed_by_user_id=row.confirmed_by_user_id,
        created_at=row.created_at,
        updated_at=row.updated_at,
    )


async def request_detection(
    db: AsyncSession,
    ctx: OrgContext,
    *,
    project_slug: str,
    temporal: TemporalConnection,
    meta: RequestMeta,
) -> DetectionOut:
    project = await projects.get_project(db, ctx, project_slug)
    source = await sources.source_by_project(db, ctx.org_id, project.id)
    if source is None:
        raise NoSourceError("Connect a repository or upload an archive first.")
    snapshot_id = None
    if source.kind == "upload":
        snap = await sources.latest_snapshot(db, ctx.org_id, project.id)
        if snap is None or snap.kind != "upload":
            raise NoSourceError("Upload an archive first.")
        snapshot_id = snap.id
    client = await temporal.client()  # fail before creating a row if Temporal is down

    detection = AppDetection(
        org_id=ctx.org_id,
        project_id=project.id,
        snapshot_id=snapshot_id,
        status="pending",
        requested_ref=source.branch if source.kind == "github" else None,
        root_directory=source.root_directory,
        created_by_user_id=ctx.principal.user_id,
    )
    db.add(detection)
    await db.flush()
    detection.workflow_id = f"detect-{detection.id}"
    audit.record(
        db, meta=meta, actor=ctx.principal.actor(), action="detection.request", org_id=ctx.org_id,
        target_type="app_detection", target_id=detection.id, metadata={"project": project.slug},
    )  # fmt: skip
    out = await _out(db, detection)
    await db.commit()

    try:
        await client.start_workflow(
            WORKFLOW_NAME,
            DetectionInput(detection_id=str(detection.id), org_id=str(ctx.org_id)),
            id=detection.workflow_id,
            task_queue=temporal.task_queue,
        )
    except Exception as exc:
        _log.warning("workflow_start_failed", error_type=type(exc).__name__)
        await set_tenant(db, ctx.org_id)
        row = await db.get(AppDetection, detection.id)
        if row is not None:
            row.status = "failed"
            row.error = "The workflow service did not accept the job. Try again shortly."
            await db.commit()
        raise ServiceUnavailableError(
            "The workflow service is unavailable. Try again shortly."
        ) from exc
    return out


async def _get(
    db: AsyncSession, ctx: OrgContext, project_slug: str, detection_id: uuid.UUID
) -> AppDetection:
    project = await projects.get_project(db, ctx, project_slug)
    row = (
        await db.execute(
            select(AppDetection).where(
                AppDetection.org_id == ctx.org_id,
                AppDetection.project_id == project.id,
                AppDetection.id == detection_id,
            )
        )
    ).scalar_one_or_none()
    if row is None:
        raise NotFoundError("Detection not found.")
    return row


async def get_detection(
    db: AsyncSession, ctx: OrgContext, *, project_slug: str, detection_id: uuid.UUID
) -> DetectionOut:
    return await _out(db, await _get(db, ctx, project_slug, detection_id))


async def list_detections(
    db: AsyncSession, ctx: OrgContext, *, project_slug: str, limit: int, cursor: uuid.UUID | None
) -> Page[DetectionOut]:
    project = await projects.get_project(db, ctx, project_slug)
    stmt = select(AppDetection).where(
        AppDetection.org_id == ctx.org_id, AppDetection.project_id == project.id
    )
    rows, next_cursor = await paginate(
        db, stmt, AppDetection.id, limit=limit, cursor=cursor, newest_first=True
    )
    return Page[DetectionOut](items=[await _out(db, r) for r in rows], next_cursor=next_cursor)


async def latest_confirmed(
    db: AsyncSession, org_id: uuid.UUID, project_id: uuid.UUID
) -> tuple[dict[str, Any], uuid.UUID] | None:
    """The most recently confirmed spec (with the root directory it was detected in)."""
    row = (
        await db.execute(
            select(AppDetection)
            .where(
                AppDetection.org_id == org_id,
                AppDetection.project_id == project_id,
                AppDetection.confirmed_at.is_not(None),
            )
            .order_by(AppDetection.confirmed_at.desc())
            .limit(1)
        )
    ).scalar_one_or_none()
    if row is None or row.confirmed_spec is None:
        return None
    return dict(row.confirmed_spec), row.id


async def confirm(
    db: AsyncSession,
    ctx: OrgContext,
    *,
    project_slug: str,
    detection_id: uuid.UUID,
    spec: AppSpecFields,
    meta: RequestMeta,
) -> DetectionOut:
    row = await _get(db, ctx, project_slug, detection_id)
    if row.status != "succeeded":
        raise ConflictError("Only a finished detection can be confirmed.")
    if spec.runtime is None:
        raise ConflictError("Choose a runtime before confirming.")
    row.confirmed_spec = spec.model_dump(mode="json")
    row.confirmed_by_user_id = ctx.principal.user_id
    row.confirmed_at = utcnow()
    await db.flush()
    audit.record(
        db, meta=meta, actor=ctx.principal.actor(), action="detection.confirm", org_id=ctx.org_id,
        target_type="app_detection", target_id=row.id,
        metadata={"runtime": spec.runtime, "framework": spec.framework},
    )  # fmt: skip
    return await _out(db, row)


async def expected_env_vars(db: AsyncSession, ctx: OrgContext, project_slug: str) -> list[str]:
    """Variable names the project's confirmed settings say the app reads (may be empty)."""
    project = await projects.get_project(db, ctx, project_slug)
    found = await latest_confirmed(db, ctx.org_id, project.id)
    if found is None:
        return []
    names = found[0].get("env_vars") or []
    return [str(n) for n in names if isinstance(n, str)]
