from __future__ import annotations

import ipaddress
import uuid
from datetime import datetime
from typing import Annotated, Any, Literal

from pydantic import AfterValidator, BaseModel, ConfigDict, Field, StringConstraints

PlanStatus = Literal[
    "planning", "no_changes", "awaiting_approval", "applying", "applied", "failed", "rejected",
    "discarded", "expired",
]  # fmt: skip
Region = Annotated[str, StringConstraints(pattern=r"^[a-z]{2}(-gov)?-[a-z]+-[0-9]$")]


def _cidr(value: str) -> str:
    try:
        net = ipaddress.ip_network(value, strict=True)
    except ValueError as exc:
        raise ValueError("Use a network address such as 10.40.0.0/16.") from exc
    if not isinstance(net, ipaddress.IPv4Network) or not net.is_private:
        raise ValueError("Use a private IPv4 range (10.0.0.0/8, 172.16.0.0/12, 192.168.0.0/16).")
    if not 16 <= net.prefixlen <= 20:
        raise ValueError("Use a /16 to /20 network.")
    return str(net)


Cidr = Annotated[
    str, StringConstraints(strip_whitespace=True, max_length=18), AfterValidator(_cidr)
]


class NetworkPlanIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    connection_id: uuid.UUID
    region: Region
    cidr_block: Cidr = "10.40.0.0/16"
    load_balancer: bool = False


class ServicePlanIn(BaseModel):
    """Run an environment on ECS behind the network's load balancer."""

    model_config = ConfigDict(extra="forbid")

    connection_id: uuid.UUID
    region: Region
    project: Annotated[str, StringConstraints(max_length=50)]
    environment: Annotated[str, StringConstraints(max_length=50)]


class PostgresPlanIn(BaseModel):
    """A PostgreSQL database for an environment that runs on AWS."""

    model_config = ConfigDict(extra="forbid")

    project: Annotated[str, StringConstraints(max_length=50)]
    environment: Annotated[str, StringConstraints(max_length=50)]
    instance_class: Literal["db.t4g.micro", "db.t4g.small", "db.t4g.medium"] = "db.t4g.micro"
    storage_gb: Annotated[int, Field(ge=20, le=1000)] = 20
    engine_version: Literal["16", "17"] = "17"


class SitePlanIn(BaseModel):
    """Host an environment's static build on S3 + CloudFront."""

    model_config = ConfigDict(extra="forbid")

    connection_id: uuid.UUID
    project: Annotated[str, StringConstraints(max_length=50)]
    environment: Annotated[str, StringConstraints(max_length=50)]
    price_class: Literal["PriceClass_100", "PriceClass_200", "PriceClass_All"] = "PriceClass_100"


class DestroyPlanIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    confirm: Annotated[str, StringConstraints(max_length=100)]


class DecisionIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    confirm: Annotated[str, StringConstraints(max_length=100)] | None = None


class ResourceChange(BaseModel):
    address: str
    actions: list[str]
    attributes: list[str] = []  # drift only: top-level attributes changed outside OpenTofu


class StackOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    name: str
    connection_id: uuid.UUID
    kind: Literal["network", "service", "postgres", "site"]
    region: str
    environment_id: uuid.UUID | None = None
    listener_port: int | None = None
    status: Literal["empty", "ready", "failed", "destroyed"]
    spec: dict[str, Any]
    outputs: dict[str, Any]
    last_applied_at: datetime | None
    open_plan_id: uuid.UUID | None = None
    drift_status: Literal["unknown", "in_sync", "drifted", "error"] = "unknown"
    drift: list[ResourceChange] = []
    drift_checked_at: datetime | None = None
    drift_error: str | None = None
    created_at: datetime


class PlanSummary(BaseModel):
    add: int
    change: int
    destroy: int
    resources: list[ResourceChange]


class PlanOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    stack_id: uuid.UUID
    stack_name: str = ""
    operation: Literal["apply", "destroy"]
    status: PlanStatus
    spec: dict[str, Any]
    summary: PlanSummary | None
    error: str | None
    requested_by_user_id: uuid.UUID | None
    decided_by_user_id: uuid.UUID | None
    self_approved: bool
    can_self_approve: bool = False
    decided_at: datetime | None
    expires_at: datetime
    started_at: datetime | None
    finished_at: datetime | None
    created_at: datetime


class PlanLogOut(BaseModel):
    content: str
    complete: bool
