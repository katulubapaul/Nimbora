from __future__ import annotations

import uuid
from datetime import datetime
from typing import Annotated, Literal

from pydantic import AfterValidator, BaseModel, ConfigDict, Field, StringConstraints

from nimbora.core.paths import git_branch, relative_path

RootDirectory = Annotated[str, AfterValidator(relative_path)]
Branch = Annotated[str, AfterValidator(git_branch)]


class GitHubStatusOut(BaseModel):
    enabled: bool
    app_slug: str | None
    reason: str | None = None


class InstallStartOut(BaseModel):
    install_url: str


class InstallCallbackIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    installation_id: Annotated[int, Field(gt=0)]
    code: Annotated[str, StringConstraints(min_length=1, max_length=200)]
    state: Annotated[str, StringConstraints(min_length=1, max_length=100)]


class InstallationOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    installation_id: int
    account_login: str
    account_type: str
    status: Literal["active", "suspended", "deleted"]
    created_at: datetime


class InstallationLinked(BaseModel):
    org_slug: str
    installation: InstallationOut


class RepositoryOut(BaseModel):
    id: int
    full_name: str
    default_branch: str
    private: bool


class GitHubSourceIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    installation: uuid.UUID = Field(description="Nimbora installation ID (not GitHub's)")
    repository_id: Annotated[int, Field(gt=0)]
    branch: Branch | None = Field(
        default=None, description="Defaults to the repository's default branch"
    )
    root_directory: RootDirectory = ""


class SnapshotOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    kind: Literal["github", "upload"]
    ref: str | None
    commit_sha: str | None
    size_bytes: int
    sha256: str
    original_filename: str | None
    created_at: datetime


class SourceOut(BaseModel):
    kind: Literal["github", "upload"]
    installation: uuid.UUID | None
    repository_id: int | None
    repository_full_name: str | None
    branch: str | None
    root_directory: str
    last_push_sha: str | None
    last_push_at: datetime | None
    latest_snapshot: SnapshotOut | None
    updated_at: datetime


class WebhookResult(BaseModel):
    status: Literal["processed", "duplicate", "ignored"]
    builds_started: int = 0
