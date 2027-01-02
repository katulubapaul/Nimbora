"""Deployment activities (worker side). All Docker access goes through the deploy agent."""

from __future__ import annotations

import asyncio
import contextlib
import time
import uuid

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from temporalio import activity
from temporalio.exceptions import ApplicationError

from nimbora.core.app_sizes import SIZES
from nimbora.core.db import utcnow
from nimbora.core.deps import set_tenant
from nimbora.core.env_names import DATABASE_NAMES
from nimbora.core.errors import NimboraError
from nimbora.core.runtime import Runtime
from nimbora.modules.builds.workflow_types import ScanRequest
from nimbora.modules.deployments import aws_ecs, aws_images, aws_sites, service
from nimbora.modules.deployments.agent_client import AgentClient, AgentError
from nimbora.modules.deployments.models import Deployment, EnvironmentRuntime, Release
from nimbora.modules.deployments.workflow_types import (
    ACT_AWS_DEPLOY,
    ACT_AWS_WAIT,
    ACT_FAIL,
    ACT_FINISH,
    ACT_PREPARE,
    ACT_PRUNE,
    ACT_REMOVE,
    ACT_ROUTE,
    ACT_SITE_PUBLISH,
    ACT_SITE_WAIT,
    ACT_START,
    ACT_TEARDOWN,
    TARGET_AWS,
    TARGET_LOCAL,
    TARGET_SITE,
    USER_FACING_ERROR,
    AwsStarted,
    ContainerRef,
    DeployInput,
    Failure,
    Started,
    TeardownInput,
)
from nimbora.modules.infra import service as infra
from nimbora.modules.orgs import service as orgs
from nimbora.modules.projects import service as projects
from nimbora.modules.providers.aws import app_secrets, sts
from nimbora.modules.variables import runtime as variables

ACT_LIVE_BUILDS = "deployments.live_builds"  # used by the scans module's rescan schedule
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
    async def prepare(self, inp: DeployInput) -> str:
        """Mark the deployment running and say where it goes: the local host or AWS."""
        async with self.runtime.db.sessionmaker() as db:
            d, _ = await self._load(db, inp.deployment_id, inp.org_id)
            if d.status in FINAL:
                raise user_error(f"This deployment is already {d.status}.")
            target = await self._aws_target(db, d)
            site = await self._site_target(db, d) if target is None else None
            d.status = "running"
            d.started_at = d.started_at or utcnow()
            await db.commit()
        if target is not None:
            return TARGET_AWS
        return TARGET_SITE if site is not None else TARGET_LOCAL

    async def _site_target(self, db: AsyncSession, d: Deployment) -> infra.SiteTarget | None:
        try:
            return await infra.site_target_for(db, d.org_id, d.environment_id)
        except NimboraError as exc:
            raise user_error(str(exc)) from exc

    @activity.defn(name=ACT_SITE_PUBLISH)
    async def site_publish(self, inp: DeployInput) -> AwsStarted:
        settings = self.runtime.settings
        async with self.runtime.db.sessionmaker() as db:
            d, release = await self._load(db, inp.deployment_id, inp.org_id)
            site = await self._site_target(db, d)
            if site is None:
                raise user_error("This environment is no longer hosted as a static site.")
            image_ref, digest, version = release.image_ref, release.image_digest, release.version
            await db.commit()
        creds = await self._aws_session(site, d)
        s3 = sts.client(settings, "s3", site.region, creds)
        cloudfront = sts.client(settings, "cloudfront", "us-east-1", creds)
        loop = asyncio.get_running_loop()

        def progress() -> None:
            loop.call_soon_threadsafe(activity.heartbeat)

        try:
            await asyncio.to_thread(
                aws_sites.publish, settings, s3, image_ref=image_ref, digest=digest,
                bucket=site.bucket, version=version, progress=progress,
            )  # fmt: skip
            await asyncio.to_thread(
                aws_sites.point_distribution, cloudfront, distribution_id=site.distribution_id,
                version=version, reference=f"nimbora-{inp.deployment_id}",
            )  # fmt: skip
        except aws_sites.SitePublishError as exc:
            raise user_error(str(exc)) from exc
        return AwsStarted(task_definition=f"releases/v{version}", url=site.url)

    @activity.defn(name=ACT_SITE_WAIT)
    async def site_wait(self, ref: ContainerRef) -> None:
        settings = self.runtime.settings
        version = int(ref.container.rsplit("v", 1)[1])
        async with self.runtime.db.sessionmaker() as db:
            d, _ = await self._load(db, ref.deployment_id, ref.org_id)
            site = await self._site_target(db, d)
            if site is None:
                raise user_error("This environment is no longer hosted as a static site.")
            await db.commit()
        creds = await self._aws_session(site, d)
        cloudfront = sts.client(settings, "cloudfront", "us-east-1", creds)
        deadline = time.monotonic() + 30 * 60
        while True:
            activity.heartbeat()
            if await asyncio.to_thread(
                aws_sites.deployed, cloudfront, distribution_id=site.distribution_id,
                version=version,
            ):  # fmt: skip
                return
            if time.monotonic() > deadline:
                raise user_error("CloudFront did not finish deploying within 30 minutes.")
            await asyncio.sleep(settings.ecs_poll_seconds)

    async def _aws_target(self, db: AsyncSession, d: Deployment) -> infra.AwsTarget | None:
        try:
            return await infra.aws_target_for(db, d.org_id, d.environment_id)
        except NimboraError as exc:
            raise user_error(str(exc)) from exc

    async def _aws_session(
        self, target: infra.AwsTarget | infra.SiteTarget, d: Deployment
    ) -> sts.SessionCredentials:
        try:
            return await asyncio.to_thread(
                sts.assume,
                self.runtime.settings,
                role_arn=target.connection.role_arn,
                external_id=target.connection.external_id,
                session_name=f"nimbora-deploy-{d.id.hex[:16]}",
            )
        except sts.VerificationError as exc:
            raise user_error(str(exc)) from exc
        except sts.TransientError as exc:
            raise ApplicationError("AWS unreachable", type="AwsUnavailable") from exc

    @activity.defn(name=ACT_AWS_DEPLOY)
    async def aws_deploy(self, inp: DeployInput) -> AwsStarted:
        """Copy the image into ECR, register a task definition, and update the service."""
        settings = self.runtime.settings
        async with self.runtime.db.sessionmaker() as db:
            d, release = await self._load(db, inp.deployment_id, inp.org_id)
            target = await self._aws_target(db, d)
            if target is None:
                raise user_error("This environment no longer runs on AWS.")
            image_ref, digest, port, version = (
                release.image_ref, release.image_digest, release.port, release.version,
            )  # fmt: skip
            env = await self._variables(db, d)
            size, tasks, _ = await projects.app_size(db, d.org_id, d.environment_id)
            await db.commit()
        cpu, memory = SIZES.get(size, SIZES["small"])
        if target.database is not None:
            clash = sorted(set(env.all()) & DATABASE_NAMES)
            if clash:
                raise user_error(
                    f"{', '.join(clash)} would override the settings of this environment's "
                    "database. Delete those variables, then deploy again."
                )
        if env.secrets and not target.connection.app_secrets_ready:
            raise user_error(
                "This environment has secrets, but the AWS connection's role predates secrets "
                "on ECS. Update the CloudFormation stack with the current template (5a-1), "
                "verify the connection again, then deploy."
            )
        creds = await self._aws_session(target, d)
        ecr = sts.client(settings, "ecr", target.region, creds)
        ecs = sts.client(settings, "ecs", target.region, creds)
        loop = asyncio.get_running_loop()

        def progress() -> None:  # called from the copy thread; heartbeats belong on the loop
            loop.call_soon_threadsafe(activity.heartbeat)

        try:
            copied = await asyncio.to_thread(
                aws_images.copy_release_image, settings, ecr, image_ref=image_ref, digest=digest,
                repository=target.repository_name, tag=f"r{version}", progress=progress,
            )  # fmt: skip
        except aws_images.ImageCopyError as exc:
            raise user_error(str(exc)) from exc
        if copied.user.split(":")[0] in ("", "root", "0"):
            raise user_error(
                "The image runs as root. Nimbora only runs images with a non-root USER."
            )
        secret_refs: dict[str, str] = {}
        if env.secrets:
            sm = sts.client(settings, "secretsmanager", target.region, creds)
            try:
                written = await asyncio.to_thread(
                    app_secrets.write, sm, environment_id=d.environment_id,
                    kms_key_id=target.connection.secrets_key_alias, values=env.secrets,
                    token=str(d.id),
                )  # fmt: skip
            except app_secrets.AppSecretsError as exc:
                raise user_error(str(exc)) from exc
            secret_refs = {k: written.value_from(k) for k in env.secrets}
        try:
            task_definition = await asyncio.to_thread(
                aws_ecs.register_task_definition, ecs, family=target.task_family,
                image=f"{target.repository_url}@{digest}", port=port,
                execution_role_arn=target.connection.execution_role_arn,
                log_group=target.log_group, region=target.region, release_version=version,
                database=aws_ecs.Database(
                    host=target.database.host, port=target.database.port,
                    name=target.database.name, username=target.database.username,
                    secret_arn=target.database.secret_arn,
                ) if target.database else None,
                variables=env.plain, secret_refs=secret_refs, cpu=cpu, memory=memory,
            )  # fmt: skip
            await asyncio.to_thread(
                aws_ecs.update_service, ecs, cluster=target.cluster_arn,
                service=target.service_name, task_definition=task_definition,
                target_group_arn=target.target_group_arn, port=port, desired_count=tasks,
            )  # fmt: skip
        except aws_ecs.EcsError as exc:
            raise user_error(str(exc)) from exc
        async with self.runtime.db.sessionmaker() as db:
            row, _ = await self._load(db, inp.deployment_id, inp.org_id)
            row.container = task_definition[:120]
            await db.commit()
        return AwsStarted(task_definition=task_definition, url=target.url)

    @activity.defn(name=ACT_AWS_WAIT)
    async def aws_wait(self, ref: ContainerRef) -> None:
        settings = self.runtime.settings
        async with self.runtime.db.sessionmaker() as db:
            d, _ = await self._load(db, ref.deployment_id, ref.org_id)
            target = await self._aws_target(db, d)
            if target is None:
                raise user_error("This environment no longer runs on AWS.")
            await db.commit()
        creds = await self._aws_session(target, d)
        ecs = sts.client(settings, "ecs", target.region, creds)
        deadline = time.monotonic() + settings.ecs_rollout_timeout_seconds
        while True:
            activity.heartbeat()
            state = await asyncio.to_thread(
                aws_ecs.rollout, ecs, cluster=target.cluster_arn, service=target.service_name,
                task_definition=ref.container,
            )  # fmt: skip
            if state.state == "completed":
                return
            if state.state == "failed":
                raise user_error(
                    "The new release did not become healthy on ECS, so ECS kept the previous one."
                    + (f" ECS said: {state.reason}" if state.reason else "")
                )
            if time.monotonic() > deadline:
                raise user_error(
                    f"The new release did not become healthy within "
                    f"{settings.ecs_rollout_timeout_seconds // 60} minutes. ECS keeps trying; "
                    "check the service in the AWS console."
                )
            await asyncio.sleep(settings.ecs_poll_seconds)

    async def _variables(self, db: AsyncSession, d: Deployment) -> variables.ResolvedVariables:
        try:
            return await variables.resolve(db, self.runtime.settings, d.org_id, d.environment_id)
        except variables.VariablesUnavailableError as exc:
            raise user_error(str(exc)) from exc

    @activity.defn(name=ACT_START)
    async def start_container(self, inp: DeployInput) -> Started:
        async with self.runtime.db.sessionmaker() as db:
            d, release = await self._load(db, inp.deployment_id, inp.org_id)
            org_id, project_id, env_id, dep_id = d.org_id, d.project_id, d.environment_id, d.id
            image, port = f"{release.image_ref}@{release.image_digest}", release.port
            env = await self._variables(db, d)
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
                    env=env.all(),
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
            url = ref.url or (await self._host(db, d))[1]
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

    @activity.defn(name=ACT_LIVE_BUILDS)
    async def live_builds(self) -> list[ScanRequest]:
        """The builds behind every environment's live release (for daily rescans), by org."""
        out: list[ScanRequest] = []
        async with self.runtime.db.sessionmaker() as db:
            for org_id in await orgs.all_org_ids(db):
                await set_tenant(db, org_id)
                rows = await db.execute(
                    select(Release.build_id)
                    .join(EnvironmentRuntime, EnvironmentRuntime.live_release_id == Release.id)
                    .where(Release.org_id == org_id, Release.build_id.is_not(None))
                    .distinct()
                )
                out += [ScanRequest(str(b), str(org_id), "schedule") for b in rows.scalars()]
                await db.commit()
        return out

    def all(self) -> list[object]:
        return [
            self.live_builds,
            self.aws_deploy,
            self.aws_wait,
            self.site_publish,
            self.site_wait,
            self.prepare,
            self.start_container,
            self.switch_route,
            self.mark_succeeded,
            self.prune,
            self.remove_container,
            self.mark_failed,
            self.teardown,
        ]
