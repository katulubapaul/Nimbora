from __future__ import annotations

import uuid
from datetime import datetime
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, StringConstraints

Metric = Literal["down", "cpu", "memory", "errors_5xx", "latency", "cost", "vulnerabilities"]
Name = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=100)]


class EmailChannelIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    kind: Literal["email"]
    name: Name
    recipients: list[uuid.UUID] = Field(min_length=1, max_length=20)  # organization members


class WebhookChannelIn(BaseModel):
    model_config = ConfigDict(extra="forbid", hide_input_in_errors=True)
    kind: Literal["webhook"]
    name: Name
    url: str = Field(min_length=8, max_length=2000)


ChannelIn = Annotated[EmailChannelIn | WebhookChannelIn, Field(discriminator="kind")]


class ChannelUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid", hide_input_in_errors=True)
    name: Name | None = None
    enabled: bool | None = None
    recipients: list[uuid.UUID] | None = Field(default=None, min_length=1, max_length=20)
    url: str | None = Field(default=None, min_length=8, max_length=2000)


class Recipient(BaseModel):
    user_id: uuid.UUID
    email: str
    display_name: str


class ChannelOut(BaseModel):
    id: uuid.UUID
    name: str
    kind: Literal["email", "webhook"]
    enabled: bool
    recipients: list[Recipient]  # current members only
    webhook_host: str | None  # the URL itself is never returned
    last_sent_at: datetime | None
    last_error: str | None
    created_at: datetime


class ChannelCreated(BaseModel):
    channel: ChannelOut
    signing_secret: str | None  # webhooks: shown once, verifies X-Nimbora-Signature


class ChannelsOut(BaseModel):
    channels: list[ChannelOut]
    email_enabled: bool
    webhooks_enabled: bool  # needs NIMBORA_SECRETS_KEY


class RuleIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    name: Name
    metric: Metric
    threshold: float = Field(default=0, ge=0, le=1e9)
    duration_minutes: int = Field(default=5, ge=1, le=60)
    channel_ids: list[uuid.UUID] = Field(default_factory=list, max_length=10)
    enabled: bool = True


class RuleUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid")
    name: Name | None = None
    threshold: float | None = Field(default=None, ge=0, le=1e9)
    duration_minutes: int | None = Field(default=None, ge=1, le=60)
    channel_ids: list[uuid.UUID] | None = Field(default=None, max_length=10)
    enabled: bool | None = None


class RuleOut(BaseModel):
    id: uuid.UUID
    name: str
    metric: Metric
    threshold: float
    duration_minutes: int
    channel_ids: list[uuid.UUID]
    enabled: bool
    state: Literal["ok", "firing"]
    description: str
    unit: str
    last_value: float | None
    last_checked_at: datetime | None
    last_error: str | None


class Delivery(BaseModel):
    channel_id: uuid.UUID
    ok: bool
    error: str | None
    at: datetime


class EventOut(BaseModel):
    id: uuid.UUID
    rule_id: uuid.UUID | None
    rule_name: str
    state: Literal["firing", "resolved"]
    value: float | None
    message: str
    deliveries: list[Delivery]
    created_at: datetime


class AlertsOut(BaseModel):
    target: Literal["local", "service", "site"]
    metrics: list[Metric]  # what this environment can measure
    rules: list[RuleOut]
    events: list[EventOut]  # newest first, last 50
    checks_enabled: bool


class TestResult(BaseModel):
    ok: bool
    error: str | None
