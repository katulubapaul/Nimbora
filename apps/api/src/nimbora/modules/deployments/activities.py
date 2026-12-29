"""Deployment activities (worker side). All Docker access goes through the deploy agent."""

from __future__ import annotations

import asyncio
import contextlib
import uuid

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from temporalio import activity
from temporalio.exceptions import ApplicationError

from nimbora.core.db import utcnow
from nimbora.core.deps import set_tenant
from nimbora.core.runtime import Runtime
from nimbora.modules.deployments import service
from nimbora.modules.deployments.agent_client import AgentClient, AgentError
from nimbora.modules.deployments.models import Deployment, EnvironmentRuntime, Release
from nimbora.modules.deployments.workflow_types import (
    ACT_FAIL,
    ACT_FINISH,
    ACT_PREPARE,
    ACT_PRUNE,
    ACT_REMOVE,
    ACT_ROUTE,
    ACT_START,
    ACT_TEARDOWN,
    USER_FACING_ERROR,
    ContainerRef,
    DeployInput,
    Failure,
    Started,
    TeardownInput,
)
from nimbora.modules.orgs import service as orgs
from nimbora.modules.projects import service as projects

FINAL = ("succeeded", "failed", "rejected", "canceled")


def user_error(message: str) -> ApplicationError:
    return ApplicationError(message, type=USER_FACING_ERROR, non_retryable=True)


def agent_failure(exc: AgentError) -> Exception:
    return (
        ApplicationError(str(exc), type="AgentUnavailable")
        if exc.retryable
        else user_error(str(exc))
    )


class DeploymentActivities:
    def __init__(self, runtime: Runtime) -> None:
        self.runtime = runtime

    def agent(self) -> AgentClient:
        try:
            return AgentClient(self.runtime.settings)
        except AgentError as exc:
            raise user_error(str(exc)) from exc

    async def _load(
        self, db: AsyncSession, deployment_id: str, org_id: str
    ) -> tuple[Deployment, Release]:
        org = uuid.UUID(org_id)
        await set_tenant(db, org)
        d = (
            await db.execute(
                select(Deployment).where(
                    Deployment.org_id == org, Deployment.id == uuid.UUID(deployment_id)
                )
            )
        ).scalar_one_or_none()
        if d is None:
            raise user_error("This deployment no longer exists.")
        release = await db.get(Release, d.release_id)
        if release is None:
            raise user_error("The release no longer exists.")
        return d, release

    @activity.defn(name=ACT_PREPARE)
    async def prepare(self, inp: DeployInput) -> None:
        async with self.runtime.db.sessionmaker() as db:
            d, _ = await self._load(db, inp.deployment_id, inp.org_id)
            if d.status in FINAL:
                raise user_error(f"This deployment is already {d.status}.")
            d.status = "running"
            d.started_at = d.started_at or utcnow()
            await db.commit()

    @activity.defn(name=ACT_START)
    async def start_container(self, inp: DeployInput) -> Started:
        async with self.runtime.db.sessionmaker() as db:
            d, release = await self._load(db, inp.deployment_id, inp.org_id)
            org_id, project_id, env_id, dep_id = d.org_id, d.project_id, d.environment_id, d.id
            image, port = f"{release.image_ref}@{release.image_digest}", release.port
            await db.commit()

        async def beat() -> None:
            while True:
                activity.heartbeat()
                await asyncio.sleep(10)

        beater = asyncio.create_task(beat())
        try:
            async with self.agent() as agent:
                container = await agent.deploy(
                    org_id=org_id,
                    project_id=project_id,
                    environment_id=env_id,
                    deployment_id=dep_id,
                    image=image,
                    port=port,
                )
        except AgentError as exc:
            raise agent_failure(exc) from exc
        finally:
            beater.cancel()
        async with self.runtime.db.sessionmaker() as db:
            d, _ = await self._load(db, inp.deployment_id, inp.org_id)
            d.container = container
            await db.commit()
        return Started(container=container)

    async def _host(self, db: AsyncSession, d: Deployment) -> tuple[str, str]:
        org_slug = await orgs.org_slug_by_id(db, d.org_id) or ""
        names = await projects.environment_names(db, d.org_id, d.environment_id)
        if names is None:
            raise user_error("The environment was deleted.")
        project_slug, env_name = names
        host = service.hostname(self.runtime.settings, org_slug, project_slug, env_name)
        return host, service.url_for(self.runtime.settings, host)

    @activity.defn(name=ACT_ROUTE)
    async def switch_route(self, ref: ContainerRef) -> None:
        async with self.runtime.db.sessionmaker() as db:
            d, release = await self._load(db, ref.deployment_id, ref.org_id)
            host, _ = await self._host(db, d)
            await db.commit()
        try:
            async with self.agent() as agent:
                await agent.route(
                    org_id=d.org_id,
                    environment_id=d.environment_id,
                    hostname=host,
                    container=ref.container,
                    port=release.port,
                )
        except AgentError as exc:
            raise agent_failure(exc) from exc

    @activity.defn(name=ACT_FINISH)
    async def mark_succeeded(self, ref: ContainerRef) -> None:
        async with self.runtime.db.sessionmaker() as db:
            d, release = await self._load(db, ref.deployment_id, ref.org_id)
            _, url = await self._host(db, d)
            d.status = "succeeded"
            d.error = None
            d.finished_at = utcnow()
            rt = await db.get(EnvironmentRuntime, d.environment_id)
            if rt is None:
                rt = EnvironmentRuntime(environment_id=d.environment_id, org_id=d.org_id)
                db.add(rt)
            rt.live_release_id, rt.live_deployment_id = release.id, d.id
            rt.container, rt.url = ref.container, url
            await db.commit()

    @activity.defn(name=ACT_PRUNE)
    async def prune(self, ref: ContainerRef) -> None:
        async with self.runtime.db.sessionmaker() as db:
            d, _ = await self._load(db, ref.deployment_id, ref.org_id)
            env_id = d.environment_id
            await db.commit()
        try:
            async with self.agent() as agent:
                await agent.prune(env_id, keep=ref.container)
        except AgentError as exc:
            raise agent_failure(exc) from exc

    @activity.defn(name=ACT_REMOVE)
    async def remove_container(self, ref: ContainerRef) -> None:
        try:
            async with self.agent() as agent:
                await agent.remove(ref.container)
        except AgentError as exc:
            raise agent_failure(exc) from exc

    @activity.defn(name=ACT_FAIL)
    async def mark_failed(self, inp: Failure) -> None:
        async with self.runtime.db.sessionmaker() as db:
            with contextlib.suppress(ApplicationError):
                d, _ = await self._load(db, inp.deployment_id, inp.org_id)
                if d.status not in FINAL:
                    d.status = "failed"
                    d.error = inp.message[:2000]
                    d.finished_at = utcnow()
                    await db.commit()

    @activity.defn(name=ACT_TEARDOWN)
    async def teardown(self, inp: TeardownInput) -> None:
        try:
            async with self.agent() as agent:
                for env_id in inp.environment_ids:
                    await agent.teardown(uuid.UUID(env_id))
        except AgentError as exc:
            raise agent_failure(exc) from exc

    def all(self) -> list[object]:
        return [
            self.prepare,
            self.start_container,
            self.switch_route,
            self.mark_succeeded,
            self.prune,
            self.remove_container,
            self.mark_failed,
            self.teardown,
        ]
