from __future__ import annotations

import uuid
from datetime import date, datetime
from typing import Literal

from pydantic import BaseModel


class EnvironmentCost(BaseModel):
    environment_id: uuid.UUID
    project: str | None
    environment: str | None  # None once deleted
    month_to_date: float
    previous_month: float


class SharedCost(BaseModel):
    name: str  # e.g. network-eu-west-1 (VPC, load balancer, cluster: shared by its apps)
    month_to_date: float
    previous_month: float


class ConnectionCosts(BaseModel):
    connection_id: uuid.UUID
    name: str
    costs_ready: bool  # the role allows Cost Explorer (template 5f-1)
    status: Literal["never", "running", "ok", "failed"]
    refreshed_at: datetime | None
    tag_status: Literal["active", "inactive", "unknown"]
    error: str | None
    currency: str
    month_to_date: float
    previous_month: float
    environments: list[EnvironmentCost]
    shared: list[SharedCost]
    unattributed_month_to_date: float  # account cost without Nimbora's tag


class CostsOut(BaseModel):
    month: str  # YYYY-MM (UTC)
    connections: list[ConnectionCosts]


class EnvironmentCostsOut(BaseModel):
    available: bool
    reason: str | None
    currency: str
    month_to_date: float
    previous_month: float
    daily: list[tuple[date, float]]  # this month
    estimated: bool  # AWS still estimates this month's amounts
    refreshed_at: datetime | None
