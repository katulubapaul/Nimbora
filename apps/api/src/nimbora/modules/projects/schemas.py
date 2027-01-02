from __future__ import annotations

import uuid
from datetime import datetime
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, StringConstraints

from nimbora.core.app_sizes import MAX_TASKS, AppSize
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
    # ECS Fargate only; changing them needs infra:write (they change the AWS bill).
    app_size: AppSize | None = None
    app_tasks: Annotated[int, Field(ge=1, le=MAX_TASKS)] | None = None


class EnvironmentOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    project_id: uuid.UUID
    name: str
    kind: EnvironmentKind
    protected: bool
    block_critical: bool
    app_size: AppSize = "small"
    app_tasks: int = 1
    created_at: datetime
    updated_at: datetime
