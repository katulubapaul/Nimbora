from __future__ import annotations

import uuid
from datetime import datetime
from typing import Literal

from pydantic import BaseModel


class ExplanationOut(BaseModel):
    id: uuid.UUID
    target_type: Literal["build", "deployment"]
    target_id: uuid.UUID
    status: Literal["queued", "running", "succeeded", "failed"]
    content: str | None  # plain text, AI-generated
    provider: str | None
    model: str | None
    input_chars: int
    redactions: int  # how many secrets were removed before sending
    error: str | None
    created_at: datetime
    finished_at: datetime | None


class AssistantStatusOut(BaseModel):
    available: bool  # configured on this instance and turned on for this organization
    configured: bool
    enabled: bool  # the organization's setting
    provider: str | None
    model: str | None
    reason: str | None
