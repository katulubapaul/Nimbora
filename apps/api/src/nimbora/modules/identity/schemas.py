from __future__ import annotations

import uuid
from dataclasses import dataclass, field
from datetime import datetime
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, EmailStr, Field, StringConstraints

from nimbora.modules.audit.schemas import Actor

UiMode = Literal["simple", "advanced"]
DisplayName = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=100)]
# Length is checked again by the password policy; this bound stops oversized bodies early.
Password = Annotated[str, StringConstraints(min_length=1, max_length=256)]


@dataclass(frozen=True, slots=True)
class Principal:
    """The authenticated caller of a request."""

    kind: Literal["session", "api_token", "agent"]  # agent: the assistant, for a user
    user_id: uuid.UUID
    credential_id: uuid.UUID  # session ID or API token ID
    token_org_id: uuid.UUID | None = None
    scopes: frozenset[str] = field(default_factory=frozenset)

    @property
    def is_session(self) -> bool:
        return self.kind == "session"

    def actor(self) -> Actor:
        if self.kind == "api_token":
            return Actor(type="api_token", id=self.credential_id, on_behalf_of_user_id=self.user_id)
        if self.kind == "agent":
            return Actor(type="agent", id=self.credential_id, on_behalf_of_user_id=self.user_id)
        return Actor(type="user", id=self.user_id)


class UserOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    email: str
    display_name: str
    ui_mode: UiMode
    created_at: datetime


class UserSummary(BaseModel):
    id: uuid.UUID
    email: str
    display_name: str


class SignupIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    email: EmailStr
    display_name: DisplayName
    password: Password
    invitation_token: Annotated[str, StringConstraints(max_length=100)] | None = None


class LoginIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    email: EmailStr
    password: Password


class SessionOut(BaseModel):
    token: str = Field(description="Bearer token. Returned only once.")
    expires_at: datetime
    user: UserOut


class ProfileUpdateIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    display_name: DisplayName | None = None
    ui_mode: UiMode | None = None


class PasswordChangeIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    current_password: Password
    new_password: Password


class ApiTokenOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    name: str
    token_prefix: str
    scopes: list[str]
    user_id: uuid.UUID
    created_at: datetime
    expires_at: datetime
    last_used_at: datetime | None
    revoked_at: datetime | None


class ApiTokenCreated(BaseModel):
    token: str = Field(description="Bearer token. Returned only once.")
    api_token: ApiTokenOut


class IdentityOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    provider: Literal["github"]
    login: str
    created_at: datetime
    last_login_at: datetime | None


class IdentitiesOut(BaseModel):
    has_password: bool
    identities: list[IdentityOut]


class GitHubStartIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    invitation_token: Annotated[str, StringConstraints(max_length=100)] | None = None


class GitHubStartOut(BaseModel):
    authorize_url: str
    state: str


class GitHubCallbackIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    code: Annotated[str, StringConstraints(min_length=1, max_length=200)]
    state: Annotated[str, StringConstraints(min_length=1, max_length=100)]


class GitHubSessionOut(SessionOut):
    created: bool = Field(description="True when this sign-in created the account.")


class ProvidersOut(BaseModel):
    github: bool
