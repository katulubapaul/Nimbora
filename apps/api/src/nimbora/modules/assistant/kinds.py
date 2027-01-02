"""Proposal kinds and what approving each needs (shared by the API and the worker)."""

from __future__ import annotations

from nimbora.modules.orgs.permissions import Permission

# The same permission as making the change by hand.
KIND_PERMISSION: dict[str, Permission] = {
    "set_variable": Permission.VARIABLES_WRITE,
    "delete_variable": Permission.VARIABLES_WRITE,
    "rollback": Permission.DEPLOYMENT_WRITE,
    "database_size": Permission.INFRA_WRITE,
}
