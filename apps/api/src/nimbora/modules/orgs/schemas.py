from __future__ import annotations

import uuid
from dataclasses import dataclass
from datetime import datetime
from typing import Annotated, Literal

from pydantic import BaseModel, BeforeValidator, ConfigDict, EmailStr, Field, StringConstraints

from nimbora.modules.identity.schemas import Principal
from nimbora.modules.orgs.permissions import Permission, Role

SLUG_PATTERN = r"^[a-z0-9]([a-z0-9-]{0,38}[a-z0-9])?$"


def _normalize_slug(value: object) -> object:
    return value.strip().lower() if isinstance(value, str) else value


# Normalize first: pydantic checks `pattern` before applying `to_lower`.
Slug = Annotated[str, BeforeValidator(_normalize_slug), StringConstraints(pattern=SLUG_PATTERN)]
Name = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=100)]


@dataclass(frozen=True, slots=True)
class OrgContext:
    """An authorized request inside one organization."""

    org_id: uuid.UUID
    org_slug: str
    org_name: str
    role: Role
    permissions: frozenset[Permission]
    principal: Principal

    def can(self, permission: Permission) -> bool:
        return permission in self.permissions


class OrgCreateIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    slug: Slug
    name: Name


# Assistant proposals an organization may let apply without a person's approval (ADR-0003).
# Never infrastructure or size changes (they cost money), never in protected environments.
AutoApprovable = Literal["set_variable", "delete_variable", "rollback", "create_alert_rule"]


class OrgUpdateIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: Name | None = None
    ai_enabled: bool | None = None
    ai_auto_approve: list[AutoApprovable] | None = Field(default=None, max_length=4)


class OrgOut(BaseModel):
    id: uuid.UUID
    slug: str
    name: str
    role: Role = Field(description="The caller's role in this organization")
    permissions: list[Permission] = Field(description="The caller's effective permissions")
    ai_enabled: bool = False
    ai_auto_approve: list[str] = Field(default_factory=list)
    created_at: datetime


class MemberOut(BaseModel):
    user_id: uuid.UUID
    email: str
    display_name: str
    role: Role
    joined_at: datetime


class MemberUpdateIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    role: Role


class InvitationCreateIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    email: EmailStr
    role: Role


InvitationStatus = Literal["pending", "accepted", "revoked", "expired"]


class InvitationOut(BaseModel):
    id: uuid.UUID
    email: str
    role: Role
    status: InvitationStatus
    invited_by_user_id: uuid.UUID | None
    created_at: datetime
    expires_at: datetime


class InvitationCreated(BaseModel):
    token: str = Field(
        description="Invitation token. Returned only once; share it with the invitee."
    )
    invitation: InvitationOut


class InvitationAcceptIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    token: Annotated[str, StringConstraints(min_length=1, max_length=100)]


class ApiTokenCreateIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: Name
    scopes: Annotated[list[Permission], Field(min_length=1, max_length=len(Permission))]
    expires_in_days: Annotated[int, Field(ge=1, le=365)] = 90
