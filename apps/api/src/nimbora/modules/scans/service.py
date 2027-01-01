"""Image scans (API side): results, rescans, and the deployment gate."""

from __future__ import annotations

import uuid

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from nimbora.core.config import Settings
from nimbora.core.deps import RequestMeta
from nimbora.core.errors import ConflictError, NotFoundError, ServiceUnavailableError
from nimbora.core.logging import get_logger
from nimbora.core.temporal import TemporalConnection
from nimbora.modules.audit import service as audit
from nimbora.modules.builds import service as builds
from nimbora.modules.orgs.schemas import OrgContext
from nimbora.modules.projects import service as projects
from nimbora.modules.scans.models import ImageScan
from nimbora.modules.scans.schemas import ScanOut, ScansOut, ScanSummary
from nimbora.modules.scans.workflow_types import SCAN_WORKFLOW, ScanRequest

_log = get_logger("nimbora.scans")
OPEN = ("queued", "running")


def enabled(settings: Settings) -> bool:
    return bool(settings.trivy_path)


async def latest(
    db: AsyncSession, org_id: uuid.UUID, *, build_id: uuid.UUID | None = None,
    image_digest: str | None = None,
) -> ImageScan | None:  # fmt: skip
    query = select(ImageScan).where(ImageScan.org_id == org_id)
    if build_id is not None:
        query = query.where(ImageScan.build_id == build_id)
    if image_digest is not None:
        query = query.where(ImageScan.image_digest == image_digest)
    return (
        await db.execute(query.order_by(ImageScan.created_at.desc()).limit(1))
    ).scalar_one_or_none()


def gate_problem(scan: ImageScan | None, settings: Settings) -> str | None:
    """Why a release may not go to an environment that blocks critical findings, or None."""
    if not enabled(settings):
        return (
            "This environment blocks releases with critical vulnerabilities, but image scanning "
            "is off on this instance (NIMBORA_TRIVY_PATH), so releases cannot be checked."
        )
    if scan is None or scan.status in OPEN:
        return "The release's image has not been scanned yet. Wait for the scan, then deploy."
    if scan.status == "failed":
        return f"The release's image scan failed ({scan.error or 'unknown error'}). Scan it again."
    if scan.critical:
        noun = "vulnerability" if scan.critical == 1 else "vulnerabilities"
        return (
            f"The release's image has {scan.critical} critical {noun}, and this environment "
            "blocks them. Update the affected packages and build again (see the build's scan)."
        )
    return None


async def list_scans(
    db: AsyncSession, ctx: OrgContext, *, project_slug: str, settings: Settings
) -> ScansOut:
    project = await projects.get_project(db, ctx, project_slug)
    newest = (
        select(ImageScan.build_id, func.max(ImageScan.created_at).label("at"))
        .where(ImageScan.org_id == ctx.org_id, ImageScan.project_id == project.id)
        .group_by(ImageScan.build_id)
        .subquery()
    )
    rows = (
        await db.execute(
            select(ImageScan)
            .join(
                newest,
                (newest.c.build_id == ImageScan.build_id) & (newest.c.at == ImageScan.created_at),
            )
            .where(ImageScan.org_id == ctx.org_id)
            .order_by(ImageScan.created_at.desc())
            .limit(100)
        )
    ).scalars()
    return ScansOut(
        enabled=enabled(settings),
        scans=[ScanSummary.model_validate(r, from_attributes=True) for r in rows],
    )


async def get_scan(
    db: AsyncSession, ctx: OrgContext, *, project_slug: str, build_id: uuid.UUID
) -> ScanOut:
    build = await builds.get_build(db, ctx, project_slug=project_slug, build_id=build_id)
    scan = await latest(db, ctx.org_id, build_id=build.id)
    if scan is None:
        raise NotFoundError("This build has not been scanned.")
    return ScanOut.model_validate(scan, from_attributes=True)


async def request_scan(
    db: AsyncSession, ctx: OrgContext, *, project_slug: str, build_id: uuid.UUID,
    settings: Settings, meta: RequestMeta, temporal: TemporalConnection,
) -> ScanSummary:  # fmt: skip
    if not enabled(settings):
        raise ServiceUnavailableError(
            "Image scanning is off on this instance (NIMBORA_TRIVY_PATH)."
        )
    build = await builds.get_build(db, ctx, project_slug=project_slug, build_id=build_id)
    if build.status != "succeeded" or not build.image_digest:
        raise ConflictError("Only successful builds have an image to scan.")
    project = await projects.get_project(db, ctx, project_slug)
    current = await latest(db, ctx.org_id, build_id=build.id)
    if current is not None and current.status in OPEN:
        raise ConflictError("A scan of this build is already running.")
    client = await temporal.client()
    scan = ImageScan(
        org_id=ctx.org_id, project_id=project.id, build_id=build.id,
        image_digest=build.image_digest, trigger="manual", status="queued", findings=[],
    )  # fmt: skip
    db.add(scan)
    await db.flush()
    audit.record(
        db, meta=meta, actor=ctx.principal.actor(), action="scan.request", org_id=ctx.org_id,
        target_type="build", target_id=build.id,
    )  # fmt: skip
    out = ScanSummary.model_validate(scan, from_attributes=True)
    await db.commit()
    try:
        await client.start_workflow(
            SCAN_WORKFLOW, ScanRequest(str(build.id), str(ctx.org_id), "manual", str(scan.id)),
            id=f"scan-{build.id}-{scan.id.hex[:8]}", task_queue=temporal.task_queue,
        )  # fmt: skip
    except Exception as exc:
        _log.warning("scan_start_failed", error_type=type(exc).__name__)
        raise ServiceUnavailableError("The workflow service did not start the scan.") from exc
    return out
