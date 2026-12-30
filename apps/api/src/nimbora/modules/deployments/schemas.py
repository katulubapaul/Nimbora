from __future__ import annotations

import uuid
from datetime import datetime
from typing import Literal

from pydantic import BaseModel, ConfigDict, model_validator

DeploymentStatus = Literal[
    "pending_approval", "queued", "running", "succeeded", "failed", "rejected", "canceled"
]


class ReleaseOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    version: int
    build_id: uuid.UUID | None
    image_ref: str
    image_digest: str
    port: int
    commit_sha: str | None
    created_at: datetime


class DeploymentOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    environment_id: uuid.UUID
    release_id: uuid.UUID
    release_version: int
    kind: Literal["deploy", "rollback"]
    status: DeploymentStatus
    error: str | None
    requested_by_user_id: uuid.UUID | None
    decided_by_user_id: uuid.UUID | None
    decided_at: datetime | None
    started_at: datetime | None
    finished_at: datetime | None
    created_at: datetime


class DeployIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    build_id: uuid.UUID | None = None
    release_id: uuid.UUID | None = None

    @model_validator(mode="after")
    def _exactly_one(self) -> DeployIn:
        if (self.build_id is None) == (self.release_id is None):
            raise ValueError("Provide exactly one of build_id (deploy) or release_id (roll back).")
        return self


class EnvironmentStatusOut(BaseModel):
    environment_id: uuid.UUID
    url: str
    live_release: ReleaseOut | None
    last_deployment: DeploymentOut | None
    deployments_enabled: bool
    reason: str | None = None
    target: Literal["local", "aws", "site"] = "local"
    target_region: str | None = None
    target_stack_id: uuid.UUID | None = None
