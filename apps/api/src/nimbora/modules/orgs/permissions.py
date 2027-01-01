"""Roles and permissions. The single source of truth for authorization decisions."""

from __future__ import annotations

from enum import StrEnum


class Role(StrEnum):
    OWNER = "owner"
    ADMIN = "admin"
    DEVELOPER = "developer"
    VIEWER = "viewer"


class Permission(StrEnum):
    ORG_READ = "org:read"
    ORG_WRITE = "org:write"
    MEMBER_READ = "member:read"
    MEMBER_WRITE = "member:write"
    OWNER_MANAGE = "owner:manage"
    PROJECT_READ = "project:read"
    PROJECT_WRITE = "project:write"
    PROJECT_DELETE = "project:delete"
    ENVIRONMENT_READ = "environment:read"
    ENVIRONMENT_WRITE = "environment:write"
    AUDIT_READ = "audit:read"
    DEPLOYMENT_WRITE = "deployment:write"
    DEPLOYMENT_APPROVE = "deployment:approve"  # never granted to API tokens: approvals are human
    CLOUD_READ = "cloud:read"
    CLOUD_WRITE = "cloud:write"  # never granted to API tokens: connecting accounts is human
    VARIABLES_WRITE = "variables:write"  # set and delete environment variables and secrets
    LOGS_READ = "logs:read"  # app output may contain anything the app prints
    ALERTS_WRITE = "alerts:write"  # alert rules and notification channels
    INFRA_READ = "infra:read"
    INFRA_WRITE = "infra:write"  # request plans
    INFRA_APPROVE = "infra:approve"  # never granted to API tokens: approvals are human
    INTEGRATION_READ = "integration:read"
    INTEGRATION_WRITE = "integration:write"
    TOKEN_WRITE = "token:write"  # manage your own API tokens
    TOKEN_ADMIN = "token:admin"  # see and revoke everyone's API tokens


_VIEWER = frozenset(
    {
        Permission.ORG_READ,
        Permission.MEMBER_READ,
        Permission.PROJECT_READ,
        Permission.ENVIRONMENT_READ,
        Permission.INTEGRATION_READ,
        Permission.CLOUD_READ,
        Permission.INFRA_READ,
        Permission.TOKEN_WRITE,
    }
)
_DEVELOPER = _VIEWER | {
    Permission.PROJECT_WRITE,
    Permission.ENVIRONMENT_WRITE,
    Permission.DEPLOYMENT_WRITE,
    Permission.VARIABLES_WRITE,
    Permission.LOGS_READ,
}
_ADMIN = _DEVELOPER | {
    Permission.ORG_WRITE,
    Permission.MEMBER_WRITE,
    Permission.PROJECT_DELETE,
    Permission.AUDIT_READ,
    Permission.INTEGRATION_WRITE,
    Permission.DEPLOYMENT_APPROVE,
    Permission.CLOUD_WRITE,
    Permission.INFRA_WRITE,
    Permission.INFRA_APPROVE,
    Permission.TOKEN_ADMIN,
    Permission.ALERTS_WRITE,
}
_OWNER = _ADMIN | {Permission.OWNER_MANAGE}

ROLE_PERMISSIONS: dict[Role, frozenset[Permission]] = {
    Role.VIEWER: _VIEWER,
    Role.DEVELOPER: frozenset(_DEVELOPER),
    Role.ADMIN: frozenset(_ADMIN),
    Role.OWNER: frozenset(_OWNER),
}

ROLE_RANK: dict[Role, int] = {Role.VIEWER: 0, Role.DEVELOPER: 1, Role.ADMIN: 2, Role.OWNER: 3}

# API tokens can never mint tokens or manage owners, whatever their creator's role.
TOKEN_SCOPABLE: frozenset[Permission] = frozenset(Permission) - {
    Permission.TOKEN_WRITE,
    Permission.TOKEN_ADMIN,
    Permission.OWNER_MANAGE,
    Permission.DEPLOYMENT_APPROVE,
    Permission.CLOUD_WRITE,
    Permission.INFRA_APPROVE,
}


def effective_permissions(role: Role, scopes: frozenset[str] | None) -> frozenset[Permission]:
    """Role permissions, narrowed to ``scopes`` (and to scopable ones) for API tokens."""
    granted = ROLE_PERMISSIONS[role]
    if scopes is None:
        return granted
    return frozenset(p for p in granted if p in TOKEN_SCOPABLE and p.value in scopes)
