"""Scan activities (worker side): run Trivy and record the result."""

from __future__ import annotations

import uuid

from sqlalchemy import select
from temporalio import activity
from temporalio.exceptions import ApplicationError

from nimbora.core.db import utcnow
from nimbora.core.deps import RequestMeta, set_tenant
from nimbora.core.runtime import Runtime
from nimbora.modules.audit import service as audit
from nimbora.modules.audit.schemas import Actor
from nimbora.modules.builds import service as builds
from nimbora.modules.scans import service, trivy
from nimbora.modules.scans.models import ImageScan
from nimbora.modules.scans.workflow_types import ACT_SCAN, ScanRequest

_SYSTEM = Actor(type="system")
_META = RequestMeta(request_id=None, ip=None, user_agent=None)


class ScanActivities:
    def __init__(self, runtime: Runtime) -> None:
        self.runtime = runtime

    @activity.defn(name=ACT_SCAN)
    async def scan_image(self, req: ScanRequest) -> str:
        settings = self.runtime.settings
        org, build_id = uuid.UUID(req.org_id), uuid.UUID(req.build_id)
        async with self.runtime.db.sessionmaker() as db:
            await set_tenant(db, org)
            target = await builds.scan_target(db, org, build_id)
            # Manual scans arrive with their row; others get one ID per workflow run, so retries
            # of this activity reuse the same row.
            info = activity.info()
            wanted = (
                uuid.UUID(req.scan_id)
                if req.scan_id
                else uuid.uuid5(
                    uuid.NAMESPACE_URL, f"nimbora-scan:{info.workflow_id}/{info.workflow_run_id}"
                )
            )
            scan = (
                await db.execute(
                    select(ImageScan).where(ImageScan.org_id == org, ImageScan.id == wanted)
                )
            ).scalar_one_or_none()
            if not service.enabled(settings) or target is None:
                if scan is not None:
                    scan.status, scan.error = (
                        "failed",
                        ("Image scanning is off." if target else "The build has no image."),
                    )
                    scan.finished_at = utcnow()
                await db.commit()
                return "skipped"
            project_id, image_ref, digest = target
            if scan is None:
                scan = ImageScan(
                    id=wanted, org_id=org, project_id=project_id, build_id=build_id,
                    image_digest=digest,
                    trigger=req.trigger, findings=[],
                )  # fmt: skip
                db.add(scan)
            scan.status, scan.started_at, scan.error = "running", utcnow(), None
            await db.commit()
            scan_id = scan.id
        image = builds.pinned_image(image_ref, digest)
        attempt = activity.info().attempt
        try:
            summary = await trivy.scan(settings, image, heartbeat=activity.heartbeat)
            version, db_updated = await trivy.version(settings)
        except trivy.ScanError as exc:
            final = attempt >= 3
            async with self.runtime.db.sessionmaker() as db:
                await set_tenant(db, org)
                row = await db.get(ImageScan, scan_id)
                if row is not None:
                    row.error = str(exc)[:500]
                    if final:
                        row.status, row.finished_at = "failed", utcnow()
                await db.commit()
            if final:
                return "failed"
            raise ApplicationError(str(exc), type="ScanFailed") from exc
        async with self.runtime.db.sessionmaker() as db:
            await set_tenant(db, org)
            row = await db.get(ImageScan, scan_id)
            if row is None:
                await db.commit()
                return "gone"
            c = summary.counts
            row.critical, row.high, row.medium = c["CRITICAL"], c["HIGH"], c["MEDIUM"]
            row.low, row.unknown = c["LOW"], c["UNKNOWN"]
            row.findings, row.findings_total = summary.findings, summary.total
            row.scanner_version, row.db_updated_at = version, db_updated
            row.status, row.finished_at, row.error = "succeeded", utcnow(), None
            audit.record(
                db, meta=_META, actor=_SYSTEM, org_id=org, action="scan.completed",
                target_type="build", target_id=build_id,
                metadata={"critical": row.critical, "high": row.high, "trigger": row.trigger},
            )  # fmt: skip
            await db.commit()
        return "succeeded"

    def all(self) -> list[object]:
        return [self.scan_image]
