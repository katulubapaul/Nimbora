from __future__ import annotations

import uuid
from dataclasses import dataclass
from datetime import datetime
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict

ActorType = Literal["user", "api_token", "system", "agent", "anonymous"]
Outcome = Literal["success", "denied", "failure"]


@dataclass(frozen=True, slots=True)
class Actor:
    type: ActorType
    id: uuid.UUID | None = None
    on_behalf_of_user_id: uuid.UUID | None = None


ANONYMOUS = Actor(type="anonymous")


class AuditEventOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    created_at: datetime
    actor_type: ActorType
    actor_id: uuid.UUID | None
    on_behalf_of_user_id: uuid.UUID | None
    action: str
    target_type: str | None
    target_id: str | None
    outcome: Outcome
    request_id: str | None
    ip: str | None
    user_agent: str | None
    metadata: dict[str, Any]
