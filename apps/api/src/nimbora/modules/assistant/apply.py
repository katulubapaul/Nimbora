"""Apply an approved proposal through the normal service code, as the approver (a person, or
the assistant acting for the asker under the organization's auto-approval policy). The services
commit their own transaction, so the caller's pending changes commit with the change."""

from __future__ import annotations

import uuid

from sqlalchemy.ext.asyncio import AsyncSession

from nimbora.core.config import Settings
from nimbora.core.deps import RequestMeta
from nimbora.core.errors import ConflictError
from nimbora.core.temporal import TemporalConnection
from nimbora.modules.alerts import service as alerts
from nimbora.modules.alerts.schemas import RuleIn
from nimbora.modules.assistant.models import Proposal
from nimbora.modules.deployments import service as deployments
from nimbora.modules.infra import service as infra
from nimbora.modules.infra.schemas import PostgresPlanIn
from nimbora.modules.orgs.schemas import OrgContext
from nimbora.modules.projects import service as projects
from nimbora.modules.variables import service as variables
from nimbora.modules.variables.schemas import VariableIn


async def apply(
    db: AsyncSession, ctx: OrgContext, p: Proposal, *, project_slug: str, env_name: str,
    settings: Settings, meta: RequestMeta, temporal: TemporalConnection,
) -> dict[str, str]:  # fmt: skip
    payload = p.payload
    if p.kind == "set_variable":
        name = str(payload["name"])
        current = await variables.current(db, ctx.org_id, p.environment_id, name)
        if current is not None and current[0]:  # a person made it a secret meanwhile
            raise ConflictError(f"{name} is now a secret; the proposal would overwrite it.")
        await variables.set_variable(
            db, ctx, project_slug=project_slug, env_name=env_name, name=name,
            body=VariableIn(value=str(payload["value"]), secret=False), settings=settings,
            meta=meta,
        )  # fmt: skip
        return {}
    if p.kind == "delete_variable":
        await variables.delete_variable(
            db, ctx, project_slug=project_slug, env_name=env_name, name=str(payload["name"]),
            meta=meta,
        )  # fmt: skip
        return {}
    if p.kind == "rollback":
        d = await deployments.request_deployment(
            db, ctx, project_slug=project_slug, env_name=env_name, build_id=None,
            release_id=uuid.UUID(str(payload["release_id"])), settings=settings,
            temporal=temporal, meta=meta,
        )  # fmt: skip
        return {"deployment_id": str(d.id), "deployment_status": d.status}
    if p.kind == "create_alert_rule":
        rule = await alerts.create_rule(
            db, ctx, project_slug=project_slug, env_name=env_name, meta=meta,
            body=RuleIn(
                name=str(payload["name"]), metric=payload["metric"],
                threshold=float(payload["threshold"]),
                duration_minutes=int(payload["duration_minutes"]),
                channel_ids=[uuid.UUID(str(c)) for c in payload.get("channel_ids") or []],
            ),
        )  # fmt: skip
        return {"rule_id": str(rule.id)}
    if p.kind == "app_size":
        env = await projects.update_environment(
            db, ctx, project_slug=project_slug, name=env_name, meta=meta,
            changes={"app_size": payload["size"], "app_tasks": int(payload["tasks"])},
        )  # fmt: skip
        await db.commit()
        return {"app_size": env.app_size, "app_tasks": str(env.app_tasks)}
    plan = await infra.request_postgres_plan(
        db, ctx,
        PostgresPlanIn(
            project=project_slug, environment=env_name,
            instance_class=payload["instance_class"], storage_gb=int(payload["storage_gb"]),
            engine_version=payload["engine_version"],
        ),
        meta=meta, temporal=temporal,
    )  # fmt: skip
    return {"plan_id": str(plan.id)}
