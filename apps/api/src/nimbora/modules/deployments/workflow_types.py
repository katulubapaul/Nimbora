"""Deployment workflow payloads (standard library only)."""

from __future__ import annotations

from dataclasses import dataclass

ACT_PREPARE = "deployments.prepare"
ACT_START = "deployments.start_container"
ACT_ROUTE = "deployments.switch_route"
ACT_PRUNE = "deployments.prune"
ACT_FINISH = "deployments.mark_succeeded"
ACT_FAIL = "deployments.mark_failed"
ACT_REMOVE = "deployments.remove_container"
ACT_TEARDOWN = "deployments.teardown"
USER_FACING_ERROR = "UserFacingError"


@dataclass(frozen=True)
class DeployInput:
    deployment_id: str
    org_id: str


@dataclass(frozen=True)
class Started:
    container: str


@dataclass(frozen=True)
class ContainerRef:
    deployment_id: str
    org_id: str
    container: str


@dataclass(frozen=True)
class Failure:
    deployment_id: str
    org_id: str
    message: str


@dataclass(frozen=True)
class TeardownInput:
    org_id: str
    environment_ids: list[str]
