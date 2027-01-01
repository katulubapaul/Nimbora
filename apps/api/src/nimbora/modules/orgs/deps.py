from __future__ import annotations

from collections.abc import Awaitable, Callable
from typing import Annotated

from fastapi import Depends, Path

from nimbora.core.deps import DbSession, Meta, set_tenant
from nimbora.core.errors import ForbiddenError, NotFoundError
from nimbora.core.runtime import Runtime, get_runtime
from nimbora.modules.audit import service as audit
from nimbora.modules.identity.deps import CurrentPrincipal
from nimbora.modules.orgs import service
from nimbora.modules.orgs.permissions import Permission
from nimbora.modules.orgs.schemas import OrgContext

OrgSlug = Annotated[str, Path(min_length=1, max_length=40)]


def require(permission: Permission) -> Callable[..., Awaitable[OrgContext]]:
    """Dependency: authorize ``permission`` in ``{org_slug}`` and scope the DB session to it.

    Non-members get 404 (existence is not disclosed). Members without the permission get 403,
    and the denial is audited in its own transaction so it survives the failed request.
    """

    async def dependency(
        org_slug: OrgSlug,
        principal: CurrentPrincipal,
        db: DbSession,
        meta: Meta,
        runtime: Annotated[Runtime, Depends(get_runtime)],
    ) -> OrgContext:
        ctx = await service.resolve_context(db, slug=org_slug, principal=principal)
        if ctx is None:
            raise NotFoundError("Organization not found.")
        if not ctx.can(permission):
            async with runtime.db.sessionmaker() as audit_db:
                await set_tenant(audit_db, ctx.org_id)
                audit.record(
                    audit_db, meta=meta, actor=principal.actor(), action="authz.denied",
                    org_id=ctx.org_id, outcome="denied",
                    metadata={"permission": permission.value, "role": ctx.role.value},
                )  # fmt: skip
                await audit_db.commit()
            raise ForbiddenError(f"This action requires the '{permission.value}' permission.")
        await set_tenant(db, ctx.org_id)
        return ctx

    dependency.__name__ = f"require_{permission.name.lower()}"
    return dependency


# Typed shorthands for route signatures: `ctx: MemberWrite`.
OrgRead = Annotated[OrgContext, Depends(require(Permission.ORG_READ))]
OrgWrite = Annotated[OrgContext, Depends(require(Permission.ORG_WRITE))]
MemberRead = Annotated[OrgContext, Depends(require(Permission.MEMBER_READ))]
MemberWrite = Annotated[OrgContext, Depends(require(Permission.MEMBER_WRITE))]
ProjectRead = Annotated[OrgContext, Depends(require(Permission.PROJECT_READ))]
ProjectWrite = Annotated[OrgContext, Depends(require(Permission.PROJECT_WRITE))]
ProjectDelete = Annotated[OrgContext, Depends(require(Permission.PROJECT_DELETE))]
EnvironmentRead = Annotated[OrgContext, Depends(require(Permission.ENVIRONMENT_READ))]
EnvironmentWrite = Annotated[OrgContext, Depends(require(Permission.ENVIRONMENT_WRITE))]
AuditRead = Annotated[OrgContext, Depends(require(Permission.AUDIT_READ))]
TokenWrite = Annotated[OrgContext, Depends(require(Permission.TOKEN_WRITE))]
DeploymentWrite = Annotated[OrgContext, Depends(require(Permission.DEPLOYMENT_WRITE))]
DeploymentApprove = Annotated[OrgContext, Depends(require(Permission.DEPLOYMENT_APPROVE))]
CloudRead = Annotated[OrgContext, Depends(require(Permission.CLOUD_READ))]
CloudWrite = Annotated[OrgContext, Depends(require(Permission.CLOUD_WRITE))]
VariablesWrite = Annotated[OrgContext, Depends(require(Permission.VARIABLES_WRITE))]
LogsRead = Annotated[OrgContext, Depends(require(Permission.LOGS_READ))]
AlertsWrite = Annotated[OrgContext, Depends(require(Permission.ALERTS_WRITE))]
InfraRead = Annotated[OrgContext, Depends(require(Permission.INFRA_READ))]
InfraWrite = Annotated[OrgContext, Depends(require(Permission.INFRA_WRITE))]
InfraApprove = Annotated[OrgContext, Depends(require(Permission.INFRA_APPROVE))]
IntegrationRead = Annotated[OrgContext, Depends(require(Permission.INTEGRATION_READ))]
IntegrationWrite = Annotated[OrgContext, Depends(require(Permission.INTEGRATION_WRITE))]
