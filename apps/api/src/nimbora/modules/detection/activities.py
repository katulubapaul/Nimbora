"""Detection activities (worker side). Each opens its own transaction scoped to the tenant."""

from __future__ import annotations

import uuid

import anyio
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from temporalio import activity
from temporalio.exceptions import ApplicationError

from nimbora.core.deps import set_tenant
from nimbora.core.errors import NimboraError
from nimbora.core.logging import get_logger
from nimbora.core.runtime import Runtime
from nimbora.modules.detection.detectors import DETECTOR_VERSION, detect
from nimbora.modules.detection.models import AppDetection
from nimbora.modules.detection.spec import AppSpec
from nimbora.modules.detection.workflow_types import (
    ACTIVITY_ANALYZE,
    ACTIVITY_FAIL,
    ACTIVITY_PREPARE,
    USER_FACING_ERROR,
    DetectionFailure,
    DetectionInput,
)
from nimbora.modules.sources import service as sources
from nimbora.modules.sources.archive import ArchiveError, open_archive
from nimbora.modules.sources.github import GitHubApp, GitHubError

_log = get_logger("nimbora.detection.activities")


def user_error(message: str) -> ApplicationError:
    return ApplicationError(message, type=USER_FACING_ERROR, non_retryable=True)


class DetectionActivities:
    def __init__(self, runtime: Runtime) -> None:
        self.runtime = runtime

    async def _load(self, db: AsyncSession, inp: DetectionInput) -> AppDetection:
        org_id = uuid.UUID(inp.org_id)
        await set_tenant(db, org_id)
        row = (
            await db.execute(
                select(AppDetection).where(
                    AppDetection.org_id == org_id, AppDetection.id == uuid.UUID(inp.detection_id)
                )
            )
        ).scalar_one_or_none()
        if row is None:
            raise user_error("This detection no longer exists.")
        return row

    @activity.defn(name=ACTIVITY_PREPARE)
    async def prepare_snapshot(self, inp: DetectionInput) -> None:
        async with self.runtime.db.sessionmaker() as db:
            row = await self._load(db, inp)
            if row.status in ("succeeded", "failed"):
                return
            row.status = "running"
            if row.snapshot_id is None:
                source = await sources.source_by_project(db, row.org_id, row.project_id)
                if source is None:
                    raise user_error("The project no longer has a source.")
                if source.kind != "github":
                    raise user_error("Upload an archive before running detection.")
                try:
                    app = GitHubApp(self.runtime.settings)
                    snapshot = await sources.create_github_snapshot(
                        db,
                        org_id=row.org_id,
                        project_id=row.project_id,
                        ref=row.requested_ref,
                        app=app,
                        store=self.runtime.artifacts,
                        settings=self.runtime.settings,
                        created_by_user_id=row.created_by_user_id,
                    )
                except (NimboraError, GitHubError) as exc:
                    raise user_error(str(getattr(exc, "detail", None) or exc)) from exc
                row.snapshot_id = snapshot.id
            await db.commit()

    @activity.defn(name=ACTIVITY_ANALYZE)
    async def analyze(self, inp: DetectionInput) -> None:
        async with self.runtime.db.sessionmaker() as db:
            row = await self._load(db, inp)
            if row.status == "succeeded":
                return
            if row.snapshot_id is None:
                raise user_error("No source snapshot is available.")
            snapshot = await sources.snapshot_by_id(db, row.org_id, row.snapshot_id)
            if snapshot is None:
                raise user_error("The source snapshot was deleted.")
            path = self.runtime.artifacts.path_for(snapshot.artifact_key)
            root = row.root_directory

            def run() -> AppSpec:
                with open_archive(path) as tree:
                    return detect(tree.subtree(root), root_directory=root)

            try:
                spec = await anyio.to_thread.run_sync(run)
            except ArchiveError as exc:
                raise user_error(str(exc)) from exc
            except FileNotFoundError as exc:
                raise user_error(
                    "The source snapshot file is missing from artifact storage."
                ) from exc
            row.result = spec.model_dump(mode="json")
            row.detector_version = DETECTOR_VERSION
            row.status = "succeeded"
            row.error = None
            await db.commit()

    @activity.defn(name=ACTIVITY_FAIL)
    async def mark_failed(self, inp: DetectionFailure) -> None:
        async with self.runtime.db.sessionmaker() as db:
            row = await self._load(db, DetectionInput(inp.detection_id, inp.org_id))
            row.status = "failed"
            row.error = inp.message[:500]
            await db.commit()
        _log.info("detection_failed", detection_id=inp.detection_id)

    def all(self) -> list[object]:
        return [self.prepare_snapshot, self.analyze, self.mark_failed]
