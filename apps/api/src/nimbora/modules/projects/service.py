"""Projects and environments. Every query filters by ``ctx.org_id`` (RLS also enforces it)."""

from __future__ import annotations

import uuid
from typing import Any

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from nimbora.core import events
from nimbora.core.deps import RequestMeta
from nimbora.core.errors import ConflictError, NotFoundError
from nimbora.core.pagination import Page, paginate
from nimbora.modules.audit import service as audit
from nimbora.modules.orgs.schemas import OrgContext
from nimbora.modules.projects.models import Environment, Project
from nimbora.modules.projects.schemas import EnvironmentOut, ProjectOut


def _record(
    db: AsyncSession,
    ctx: OrgContext,
    meta: RequestMeta,
    action: str,
    target_type: str,
    target_id: uuid.UUID,
    metadata: dict[str, Any] | None = None,
) -> None:
    audit.record(
        db, meta=meta, actor=ctx.principal.actor(), action=action, org_id=ctx.org_id,
        target_type=target_type, target_id=target_id, metadata=metadata,
    )  # fmt: skip


async def _flush_or_conflict(db: AsyncSession, message: str) -> None:
    try:
        await db.flush()
    except IntegrityError as exc:
        await db.rollback()
        raise ConflictError(message) from exc


# --- projects ----------------------------------------------------------------------------


async def get_project(db: AsyncSession, ctx: OrgContext, slug: str) -> Project:
    project = (
        await db.execute(
            select(Project).where(Project.org_id == ctx.org_id, Project.slug == slug.lower())
        )
    ).scalar_one_or_none()
    if project is None:
        raise NotFoundError("Project not found.")
    return project


async def list_projects(
    db: AsyncSession, ctx: OrgContext, *, limit: int, cursor: uuid.UUID | None
) -> Page[ProjectOut]:
    stmt = select(Project).where(Project.org_id == ctx.org_id)
    rows, next_cursor = await paginate(db, stmt, Project.id, limit=limit, cursor=cursor)
    return Page[ProjectOut](
        items=[ProjectOut.model_validate(p) for p in rows], next_cursor=next_cursor
    )


async def create_project(
    db: AsyncSession,
    ctx: OrgContext,
    *,
    slug: str,
    name: str,
    description: str | None,
    meta: RequestMeta,
) -> ProjectOut:
    project = Project(org_id=ctx.org_id, slug=slug, name=name, description=description or None)
    db.add(project)
    await _flush_or_conflict(db, "A project with this slug already exists.")
    _record(db, ctx, meta, "project.create", "project", project.id, {"slug": slug})
    return ProjectOut.model_validate(project)


async def update_project(
    db: AsyncSession,
    ctx: OrgContext,
    *,
    slug: str,
    changes: dict[str, Any],
    meta: RequestMeta,
) -> ProjectOut:
    project = await get_project(db, ctx, slug)
    if changes.get("name") is None:
        changes.pop("name", None)  # name cannot be cleared
    if "description" in changes:
        changes["description"] = changes["description"] or None  # "" clears the description
    changed = [k for k, v in changes.items() if getattr(project, k) != v]
    for key in changed:
        setattr(project, key, changes[key])
    if changed:
        await db.flush()
        _record(db, ctx, meta, "project.update", "project", project.id, {"fields": changed})
    return ProjectOut.model_validate(project)


async def delete_project(
    db: AsyncSession, ctx: OrgContext, *, slug: str, meta: RequestMeta
) -> None:
    project = await get_project(db, ctx, slug)
    env_ids = (
        (
            await db.execute(
                select(Environment.id).where(
                    Environment.org_id == ctx.org_id, Environment.project_id == project.id
                )
            )
        )
        .scalars()
        .all()
    )
    # Let higher modules (deployments) stop what runs for these environments.
    await events.emit(
        "project.deleting", db, events.ResourceDeleting(ctx.org_id, project.id, tuple(env_ids))
    )
    await db.delete(project)  # environments are removed by ON DELETE CASCADE
    _record(db, ctx, meta, "project.delete", "project", project.id, {"slug": project.slug})


# --- environments ------------------------------------------------------------------------


async def _get_environment(
    db: AsyncSession, ctx: OrgContext, project: Project, name: str
) -> Environment:
    env = (
        await db.execute(
            select(Environment).where(
                Environment.org_id == ctx.org_id,
                Environment.project_id == project.id,
                Environment.name == name.lower(),
            )
        )
    ).scalar_one_or_none()
    if env is None:
        raise NotFoundError("Environment not found.")
    return env


async def get_environment_row(
    db: AsyncSession, ctx: OrgContext, project: Project, name: str
) -> Environment:
    """The environment ORM row (for higher modules that key data by environment ID)."""
    return await _get_environment(db, ctx, project, name)


async def environment_names(
    db: AsyncSession, org_id: uuid.UUID, environment_id: uuid.UUID
) -> tuple[str, str] | None:
    """(project slug, environment name) for an environment, or None if it was deleted."""
    row = (
        await db.execute(
            select(Project.slug, Environment.name)
            .join(Project, Project.id == Environment.project_id)
            .where(Environment.org_id == org_id, Environment.id == environment_id)
        )
    ).one_or_none()
    return (row[0], row[1]) if row else None


async def app_size(
    db: AsyncSession, org_id: uuid.UUID, environment_id: uuid.UUID
) -> tuple[str, int, bool]:
    """(size, tasks, protected) of an environment (defaults if it is gone)."""
    row = (
        await db.execute(
            select(Environment.app_size, Environment.app_tasks, Environment.protected).where(
                Environment.org_id == org_id, Environment.id == environment_id
            )
        )
    ).one_or_none()
    return (row[0], int(row[1]), bool(row[2])) if row else ("small", 1, False)


async def lock_environment(db: AsyncSession, ctx: OrgContext, environment_id: uuid.UUID) -> None:
    """Serialize operations on one environment (e.g. deployments) for this transaction."""
    await db.execute(
        select(Environment.id)
        .where(Environment.org_id == ctx.org_id, Environment.id == environment_id)
        .with_for_update()
    )


async def get_environment(
    db: AsyncSession, ctx: OrgContext, *, project_slug: str, name: str
) -> EnvironmentOut:
    project = await get_project(db, ctx, project_slug)
    return EnvironmentOut.model_validate(await _get_environment(db, ctx, project, name))


async def list_environments(
    db: AsyncSession,
    ctx: OrgContext,
    *,
    project_slug: str,
    limit: int,
    cursor: uuid.UUID | None,
) -> Page[EnvironmentOut]:
    project = await get_project(db, ctx, project_slug)
    stmt = select(Environment).where(
        Environment.org_id == ctx.org_id, Environment.project_id == project.id
    )
    rows, next_cursor = await paginate(db, stmt, Environment.id, limit=limit, cursor=cursor)
    return Page[EnvironmentOut](
        items=[EnvironmentOut.model_validate(e) for e in rows], next_cursor=next_cursor
    )


async def create_environment(
    db: AsyncSession,
    ctx: OrgContext,
    *,
    project_slug: str,
    name: str,
    kind: str,
    protected: bool,
    meta: RequestMeta,
    block_critical: bool = False,
) -> EnvironmentOut:
    project = await get_project(db, ctx, project_slug)
    env = Environment(
        org_id=ctx.org_id, project_id=project.id, name=name, kind=kind, protected=protected,
        block_critical=block_critical,
    )  # fmt: skip
    db.add(env)
    await _flush_or_conflict(db, "An environment with this name already exists in the project.")
    _record(
        db, ctx, meta, "environment.create", "environment", env.id,
        {"project": project.slug, "name": name, "kind": kind, "protected": protected,
         "block_critical": block_critical},
    )  # fmt: skip
    return EnvironmentOut.model_validate(env)


async def update_environment(
    db: AsyncSession,
    ctx: OrgContext,
    *,
    project_slug: str,
    name: str,
    changes: dict[str, Any],
    meta: RequestMeta,
) -> EnvironmentOut:
    project = await get_project(db, ctx, project_slug)
    env = await _get_environment(db, ctx, project, name)
    changed = {k: v for k, v in changes.items() if getattr(env, k) != v}
    for key, value in changed.items():
        setattr(env, key, value)
    if changed:
        await db.flush()
        _record(db, ctx, meta, "environment.update", "environment", env.id, {"changes": changed})
    return EnvironmentOut.model_validate(env)


async def delete_environment(
    db: AsyncSession, ctx: OrgContext, *, project_slug: str, name: str, meta: RequestMeta
) -> None:
    project = await get_project(db, ctx, project_slug)
    env = await _get_environment(db, ctx, project, name)
    await events.emit(
        "environment.deleting", db, events.ResourceDeleting(ctx.org_id, project.id, (env.id,))
    )
    await db.delete(env)
    _record(
        db, ctx, meta, "environment.delete", "environment", env.id,
        {"project": project.slug, "name": env.name},
    )  # fmt: skip
