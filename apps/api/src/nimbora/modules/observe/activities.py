"""Observation activities (worker side): app logs and metrics from the deploy agent or AWS."""

from __future__ import annotations

import asyncio
import json
import time
import uuid
from dataclasses import asdict
from datetime import UTC, datetime, timedelta
from typing import Any

from temporalio import activity
from temporalio.exceptions import ApplicationError

from nimbora.core.deps import set_tenant
from nimbora.core.errors import NimboraError
from nimbora.core.runtime import Runtime
from nimbora.modules.deployments import service as deployments
from nimbora.modules.deployments.agent_client import AgentClient, AgentError
from nimbora.modules.infra import service as infra
from nimbora.modules.observe.schemas import RANGE_SECONDS
from nimbora.modules.observe.workflow_types import ACT_READ, USER_FACING_ERROR, ReadRequest
from nimbora.modules.providers.aws import cloudwatch, sts

_WINDOWS = {v: k for k, v in RANGE_SECONDS.items()}


def user_error(message: str) -> ApplicationError:
    return ApplicationError(message, type=USER_FACING_ERROR, non_retryable=True)


def _unavailable(kind: str, source: str, reason: str, req: ReadRequest) -> dict[str, Any]:
    if kind == "logs":
        return {
            "source": source, "available": False, "reason": reason, "lines": [],
            "truncated": False,
        }  # fmt: skip
    return {
        "source": source, "available": False, "reason": reason,
        "window": _WINDOWS.get(req.window_seconds, "1h"), "series": [], "current": None,
    }  # fmt: skip


def matches(message: str, search: str) -> bool:
    return not search or search.casefold() in message.casefold()


class ObserveActivities:
    def __init__(self, runtime: Runtime) -> None:
        self.runtime = runtime

    async def _client(self, target: infra.ObservedTarget, service: str) -> Any:
        conn = target.connection
        try:
            creds = await asyncio.to_thread(
                sts.assume, self.runtime.settings, role_arn=conn.role_arn,
                external_id=conn.external_id,
                session_name=f"nimbora-observe-{uuid.uuid4().hex[:12]}",
            )  # fmt: skip
        except sts.VerificationError as exc:
            raise user_error(str(exc)) from exc
        except sts.TransientError as exc:
            raise user_error("Nimbora could not reach AWS. Try again.") from exc
        return sts.client(self.runtime.settings, service, target.region, creds)

    async def _local(self, req: ReadRequest, container: str | None) -> dict[str, Any]:
        settings = self.runtime.settings
        if container is None:
            return _unavailable(req.kind, "docker", "Nothing is deployed here yet.", req)
        org, env = uuid.UUID(req.org_id), uuid.UUID(req.environment_id)
        try:
            async with AgentClient(settings) as agent:
                if req.kind == "logs":
                    raw = await agent.logs(
                        org_id=org, environment_id=env, container=container,
                        since=int(time.time()) - req.since_seconds, tail=req.limit,
                    )  # fmt: skip
                    lines = [x for x in raw if matches(x["message"], req.search)]
                    return {"source": "docker", "available": True, "reason": None,
                            "lines": lines, "truncated": len(raw) >= req.limit}  # fmt: skip
                usage = await agent.stats(org_id=org, environment_id=env, container=container)
        except AgentError as exc:
            if exc.retryable:
                raise ApplicationError(str(exc), type="AgentUnavailable") from exc
            return _unavailable(req.kind, "docker", str(exc), req)
        return {"source": "docker", "available": usage is not None,
                "reason": None if usage else "The app is not running.",
                "window": _WINDOWS.get(req.window_seconds, "1h"), "series": [],
                "current": usage}  # fmt: skip

    async def _aws(self, req: ReadRequest, target: infra.ObservedTarget) -> dict[str, Any]:
        settings = self.runtime.settings
        now = datetime.now(UTC)
        try:
            if req.kind == "logs":
                if target.kind == "site" or not target.log_group:
                    return _unavailable(
                        "logs", "none",
                        "Static sites have no server, so there are no app logs. (CloudFront "
                        "access logs are not enabled.)", req,
                    )  # fmt: skip
                logs = await self._client(target, "logs")
                lines, truncated = await asyncio.to_thread(
                    cloudwatch.read_logs, logs, group=target.log_group,
                    since=now - timedelta(seconds=req.since_seconds), limit=req.limit,
                    search=req.search, max_bytes=settings.logs_max_bytes,
                )  # fmt: skip
                return {"source": "cloudwatch", "available": True, "reason": None,
                        "lines": [asdict(x) for x in lines], "truncated": truncated}  # fmt: skip
            if target.kind == "site":
                if not target.distribution_id:
                    return _unavailable("metrics", "cloudwatch", "The site is not ready.", req)
                specs = cloudwatch.site_metrics(target.distribution_id)
            else:
                if not (target.cluster_arn and target.service_name):
                    return _unavailable("metrics", "cloudwatch", "The app is not ready.", req)
                specs = cloudwatch.ecs_metrics(
                    cluster_arn=target.cluster_arn, service=target.service_name,
                    load_balancer_arn=target.load_balancer_arn or "",
                    target_group_arn=target.target_group_arn or "",
                )  # fmt: skip
            if not target.connection.metrics_ready:
                return _unavailable(
                    "metrics", "cloudwatch",
                    "The AWS connection's role predates metrics. Update the CloudFormation stack "
                    "with the current template (5c-1), then verify the connection again.", req,
                )  # fmt: skip
            cw = await self._client(target, "cloudwatch")
            series = await asyncio.to_thread(
                cloudwatch.read_metrics, cw, specs, end=now,
                window=timedelta(seconds=req.window_seconds),
            )  # fmt: skip
        except cloudwatch.CloudWatchError as exc:
            return _unavailable(req.kind, "cloudwatch", str(exc), req)
        return {"source": "cloudwatch", "available": True, "reason": None,
                "window": _WINDOWS.get(req.window_seconds, "1h"),
                "series": [asdict(s) for s in series], "current": None}  # fmt: skip

    async def collect(self, req: ReadRequest) -> dict[str, Any]:
        """One read, returned (the assistant's tools call this directly on the worker)."""
        org, env = uuid.UUID(req.org_id), uuid.UUID(req.environment_id)
        async with self.runtime.db.sessionmaker() as db:
            await set_tenant(db, org)
            try:
                target = await infra.observed_target(db, org, env)
            except NimboraError as exc:
                result = _unavailable(req.kind, "none", str(exc), req)
                target = None
            else:
                result = {}
            container = await deployments.live_container(db, org, env) if target is None else None
            await db.commit()
        if not result:
            result = await (self._aws(req, target) if target else self._local(req, container))
        return result

    @activity.defn(name=ACT_READ)
    async def read(self, req: ReadRequest) -> str:
        result = await self.collect(req)
        path = self.runtime.artifacts.path_for(req.result_key)
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_name(f".{path.name}.tmp")
        tmp.write_text(json.dumps(result))
        tmp.replace(path)
        return req.result_key

    def all(self) -> list[object]:
        return [self.read]
