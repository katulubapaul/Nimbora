"""Build activities (worker side)."""

from __future__ import annotations

import shutil
import tempfile
import uuid
from pathlib import Path

import anyio
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from temporalio import activity
from temporalio.exceptions import ApplicationError

from nimbora.core.db import utcnow
from nimbora.core.deps import set_tenant
from nimbora.core.errors import NimboraError
from nimbora.core.logging import get_logger
from nimbora.core.runtime import Runtime
from nimbora.modules.builds import dockerfile
from nimbora.modules.builds.buildkit import BuildFailedError, run_build
from nimbora.modules.builds.models import Build
from nimbora.modules.builds.workflow_types import (
    ACTIVITY_CANCELED,
    ACTIVITY_FAIL,
    ACTIVITY_PREPARE,
    ACTIVITY_RUN,
    USER_FACING_ERROR,
    BuildFailure,
    BuildInput,
)
from nimbora.modules.detection.spec import AppSpecFields
from nimbora.modules.sources import service as sources
from nimbora.modules.sources.archive import ArchiveError, open_archive
from nimbora.modules.sources.github import GitHubApp, GitHubError

_log = get_logger("nimbora.builds.activities")
FINAL = ("succeeded", "failed", "canceled")


def user_error(message: str) -> ApplicationError:
    return ApplicationError(message, type=USER_FACING_ERROR, non_retryable=True)


def prepare_context(
    archive: Path, root_directory: str, spec: AppSpecFields, work: Path, max_bytes: int
) -> tuple[Path, Path, str]:
    """Extract the context and write the Dockerfile. Returns (context, dockerfile dir, name)."""
    context = work / "context"
    df_dir = work / "dockerfile"
    context.mkdir()
    df_dir.mkdir()
    with open_archive(archive) as full:
        tree = full.subtree(root_directory)
        existing_ignore = tree.read_text(".dockerignore")
        plan = dockerfile.generate(spec)
        if plan.dockerfile is None:
            name = plan.repo_dockerfile or "Dockerfile"
            if not tree.exists(name):
                raise dockerfile.DockerfileError(f"The repository has no {name}.")
        tree.copy_to(context, max_total_bytes=max_bytes)
    (context / ".dockerignore").write_text(dockerfile.dockerignore(existing_ignore))
    if plan.dockerfile is None:
        return context, context, plan.repo_dockerfile or "Dockerfile"
    (df_dir / "Dockerfile").write_text(plan.dockerfile)
    return context, df_dir, "Dockerfile"


class BuildActivities:
    def __init__(self, runtime: Runtime) -> None:
        self.runtime = runtime

    async def _load(self, db: AsyncSession, build_id: str, org_id: str) -> Build:
        org = uuid.UUID(org_id)
        await set_tenant(db, org)
        row = (
            await db.execute(
                select(Build).where(Build.org_id == org, Build.id == uuid.UUID(build_id))
            )
        ).scalar_one_or_none()
        if row is None:
            raise user_error("This build no longer exists.")
        return row

    @activity.defn(name=ACTIVITY_PREPARE)
    async def prepare(self, inp: BuildInput) -> None:
        async with self.runtime.db.sessionmaker() as db:
            row = await self._load(db, inp.build_id, inp.org_id)
            if row.status in FINAL:
                return
            row.status = "running"
            row.started_at = row.started_at or utcnow()
            if row.snapshot_id is None:
                try:
                    snapshot = await sources.create_github_snapshot(
                        db,
                        org_id=row.org_id,
                        project_id=row.project_id,
                        ref=row.commit_sha or row.ref,
                        app=GitHubApp(self.runtime.settings),
                        store=self.runtime.artifacts,
                        settings=self.runtime.settings,
                        created_by_user_id=row.created_by_user_id,
                    )
                except (NimboraError, GitHubError) as exc:
                    raise user_error(str(getattr(exc, "detail", None) or exc)) from exc
                row.snapshot_id = snapshot.id
                row.commit_sha = snapshot.commit_sha
            await db.commit()

    @activity.defn(name=ACTIVITY_RUN)
    async def run(self, inp: BuildInput) -> None:
        settings = self.runtime.settings
        async with self.runtime.db.sessionmaker() as db:
            row = await self._load(db, inp.build_id, inp.org_id)
            if row.status in FINAL:
                return
            if row.snapshot_id is None:
                raise user_error("No source snapshot is available for this build.")
            snapshot = await sources.snapshot_by_id(db, row.org_id, row.snapshot_id)
            if snapshot is None:
                raise user_error("The source snapshot was deleted.")
            archive = self.runtime.artifacts.path_for(snapshot.artifact_key)
            log_path = self.runtime.artifacts.path_for(row.log_key)
            spec = AppSpecFields.model_validate(row.spec)
            root, image = row.root_directory, row.image_ref
            await db.commit()  # do not hold a transaction open during the build

        await anyio.Path(log_path.parent).mkdir(parents=True, exist_ok=True)
        work = Path(tempfile.mkdtemp(prefix="nimbora-build-", dir=settings.build_work_dir))
        try:
            try:
                context, df_dir, df_name = await anyio.to_thread.run_sync(
                    prepare_context, archive, root, spec, work, settings.build_context_max_bytes
                )
            except (ArchiveError, dockerfile.DockerfileError) as exc:
                raise user_error(str(exc)) from exc
            try:
                result = await run_build(
                    settings,
                    context_dir=context,
                    dockerfile_dir=df_dir,
                    dockerfile_name=df_name,
                    image=image,
                    log_path=log_path,
                    heartbeat=activity.heartbeat,
                )
            except BuildFailedError as exc:
                await self._set_log_size(inp, log_path)
                raise user_error(str(exc)) from exc
        finally:
            await anyio.to_thread.run_sync(shutil.rmtree, work, True)

        async with self.runtime.db.sessionmaker() as db:
            row = await self._load(db, inp.build_id, inp.org_id)
            row.status = "succeeded"
            row.image_digest = result.digest
            row.log_bytes = result.log_bytes
            row.finished_at = utcnow()
            row.error = None
            await db.commit()

    async def _set_log_size(self, inp: BuildInput, log_path: Path) -> None:
        size = (
            (await anyio.Path(log_path).stat()).st_size
            if await anyio.Path(log_path).exists()
            else 0
        )
        async with self.runtime.db.sessionmaker() as db:
            row = await self._load(db, inp.build_id, inp.org_id)
            row.log_bytes = size
            await db.commit()

    async def _finish(self, inp: BuildFailure, status: str) -> None:
        async with self.runtime.db.sessionmaker() as db:
            row = await self._load(db, inp.build_id, inp.org_id)
            if row.status in FINAL:
                return
            row.status = status
            row.error = None if status == "canceled" else inp.message[:500]
            row.finished_at = utcnow()
            log = anyio.Path(self.runtime.artifacts.path_for(row.log_key))
            if await log.exists():
                row.log_bytes = (await log.stat()).st_size
            await db.commit()

    @activity.defn(name=ACTIVITY_FAIL)
    async def mark_failed(self, inp: BuildFailure) -> None:
        await self._finish(inp, "failed")

    @activity.defn(name=ACTIVITY_CANCELED)
    async def mark_canceled(self, inp: BuildFailure) -> None:
        await self._finish(inp, "canceled")

    def all(self) -> list[object]:
        return [self.prepare, self.run, self.mark_failed, self.mark_canceled]
