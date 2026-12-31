from __future__ import annotations

import uuid
from datetime import datetime
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, StringConstraints

from nimbora.modules.orgs.schemas import Name, Slug

EnvironmentKind = Literal["production", "staging", "preview", "development"]
Description = Annotated[str, StringConstraints(strip_whitespace=True, max_length=500)]


class ProjectCreateIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    slug: Slug
    name: Name
    description: Description | None = None


class ProjectUpdateIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: Name | None = None
    description: Description | None = None


class ProjectOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    slug: str
    name: str
    description: str | None
    created_at: datetime
    updated_at: datetime


class EnvironmentCreateIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: Slug
    kind: EnvironmentKind
    protected: bool = False
    block_critical: bool = False


class EnvironmentUpdateIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    kind: EnvironmentKind | None = None
    protected: bool | None = None
    block_critical: bool | None = None


class EnvironmentOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    project_id: uuid.UUID
    name: str
    kind: EnvironmentKind
    protected: bool
    block_critical: bool
    created_at: datetime
    updated_at: datetime
