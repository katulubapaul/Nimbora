"""Proposal kinds and what approving each needs (shared by the API and the worker)."""

from __future__ import annotations

from typing import get_args

from nimbora.modules.orgs.permissions import Permission
from nimbora.modules.orgs.schemas import AutoApprovable

# The same permission as making the change by hand.
KIND_PERMISSION: dict[str, Permission] = {
    "set_variable": Permission.VARIABLES_WRITE,
    "delete_variable": Permission.VARIABLES_WRITE,
    "rollback": Permission.DEPLOYMENT_WRITE,
    "database_size": Permission.INFRA_WRITE,
    "create_alert_rule": Permission.ALERTS_WRITE,
    "app_size": Permission.INFRA_WRITE,
}
# Kinds an organization may let apply without a person (never ones that change the AWS bill).
AUTO_APPROVABLE: frozenset[str] = frozenset(get_args(AutoApprovable))
