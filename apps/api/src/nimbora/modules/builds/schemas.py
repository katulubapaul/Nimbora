from __future__ import annotations

import uuid
from datetime import datetime
from typing import Literal

from pydantic import BaseModel, ConfigDict

from nimbora.modules.detection.spec import AppSpecFields

BuildStatus = Literal["queued", "running", "succeeded", "failed", "canceled"]


class BuildOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    status: BuildStatus
    trigger: Literal["manual", "push"]
    ref: str | None
    commit_sha: str | None
    root_directory: str
    spec: AppSpecFields
    image_ref: str
    image_digest: str | None
    error: str | None
    log_bytes: int
    started_at: datetime | None
    finished_at: datetime | None
    created_at: datetime


class BuildLogOut(BaseModel):
    content: str
    offset: int
    next_offset: int
    complete: bool = False


class BuildsStatusOut(BaseModel):
    enabled: bool
    reason: str | None = None
