from __future__ import annotations

import uuid
from datetime import datetime
from typing import Literal

from pydantic import BaseModel

from nimbora.modules.detection.spec import AppSpec, AppSpecFields
from nimbora.modules.sources.schemas import SnapshotOut

DetectionStatus = Literal["pending", "running", "succeeded", "failed"]


class DetectionOut(BaseModel):
    id: uuid.UUID
    status: DetectionStatus
    requested_ref: str | None
    root_directory: str
    snapshot: SnapshotOut | None
    detector_version: str | None
    result: AppSpec | None
    error: str | None
    confirmed_spec: AppSpecFields | None
    confirmed_at: datetime | None
    confirmed_by_user_id: uuid.UUID | None
    created_at: datetime
    updated_at: datetime
