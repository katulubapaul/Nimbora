from __future__ import annotations

import uuid
from datetime import datetime
from typing import Annotated, Any, Literal

from pydantic import AfterValidator, BaseModel, ConfigDict, Field, StringConstraints

from nimbora.modules.providers.aws.templates import account_of

ConnectionStatus = Literal["pending", "verifying", "verified", "failed"]
Region = Annotated[str, StringConstraints(pattern=r"^[a-z]{2}(-gov)?-[a-z]+-[0-9]$")]
Name = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=100)]


def _role_arn(value: str) -> str:
    account_of(value)  # raises ValueError with a helpful message
    return value


RoleArn = Annotated[
    str, StringConstraints(strip_whitespace=True, max_length=600), AfterValidator(_role_arn)
]


class CloudStatusOut(BaseModel):
    aws_enabled: bool
    reason: str | None = None
    principal_arn: str | None = None


class ConnectionIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: Name
    default_region: Region = "us-east-1"


class ConnectionUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: Name | None = None
    default_region: Region | None = None
    role_arn: RoleArn | None = None


class ConnectionOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    name: str
    provider: Literal["aws"]
    external_id: str
    default_region: str
    role_arn: str | None
    account_id: str | None
    status: ConnectionStatus
    last_error: str | None
    last_checked_at: datetime | None
    verified_at: datetime | None
    template_version: str | None = Field(
        description="Role template version confirmed by the last verification."
    )
    infra_ready: bool = Field(
        default=False, description="Verified with a role that can run infrastructure plans."
    )
    apps_ready: bool = Field(
        default=False, description="Verified with a role that can run apps on ECS (4c+)."
    )
    databases_ready: bool = Field(
        default=False, description="Verified with a role that can create databases (4d+)."
    )
    sites_ready: bool = Field(
        default=False, description="Verified with a role that can host static sites (4e+)."
    )
    created_at: datetime
    updated_at: datetime


class SetupOut(BaseModel):
    state_bucket: str | None = Field(description="Known once the role ARN gives the account.")
    principal_arn: str
    external_id: str
    role_name: str
    stack_name: str
    template_version: str
    trust_policy: dict[str, Any]
    template: dict[str, Any] = Field(description="CloudFormation template (JSON)")
    commands: list[str]
