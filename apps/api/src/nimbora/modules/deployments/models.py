from __future__ import annotations

import uuid
from datetime import datetime

from sqlalchemy import (
    CheckConstraint,
    DateTime,
    ForeignKey,
    ForeignKeyConstraint,
    Index,
    Integer,
    String,
    UniqueConstraint,
    Uuid,
)
from sqlalchemy.orm import Mapped, mapped_column

from nimbora.core.db import Base, CreatedAtMixin, IdMixin, TimestampMixin

DEPLOYMENT_STATUSES = (
    "pending_approval",
    "queued",
    "running",
    "succeeded",
    "failed",
    "rejected",
    "canceled",
)


class Release(IdMixin, CreatedAtMixin, Base):
    """Immutable. Row-level security: tenant-scoped."""

    __tablename__ = "releases"
    __table_args__ = (
        UniqueConstraint("environment_id", "version"),
        ForeignKeyConstraint(
            ["project_id", "org_id"],
            ["projects.id", "projects.org_id"],
            ondelete="CASCADE",
            name="fk_releases_project_id_org_id_projects",
        ),
        Index("ix_releases_environment_id_id", "environment_id", "id"),
    )

    org_id: Mapped[uuid.UUID] = mapped_column(Uuid)
    project_id: Mapped[uuid.UUID] = mapped_column(Uuid)
    environment_id: Mapped[uuid.UUID] = mapped_column(
        Uuid, ForeignKey("environments.id", ondelete="CASCADE")
    )
    version: Mapped[int] = mapped_column(Integer)
    build_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid, ForeignKey("builds.id", ondelete="SET NULL")
    )
    image_ref: Mapped[str] = mapped_column(String(300))
    image_digest: Mapped[str] = mapped_column(String(71))
    port: Mapped[int] = mapped_column(Integer)
    commit_sha: Mapped[str | None] = mapped_column(String(40))
    created_by_user_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid, ForeignKey("users.id", ondelete="SET NULL")
    )


class Deployment(IdMixin, TimestampMixin, Base):
    """Row-level security: tenant-scoped."""

    __tablename__ = "deployments"
    __table_args__ = (
        ForeignKeyConstraint(
            ["project_id", "org_id"],
            ["projects.id", "projects.org_id"],
            ondelete="CASCADE",
            name="fk_deployments_project_id_org_id_projects",
        ),
        CheckConstraint(
            "status IN ('pending_approval', 'queued', 'running', 'succeeded', 'failed', "
            "'rejected', 'canceled')",
            name="status",
        ),
        CheckConstraint("kind IN ('deploy', 'rollback')", name="kind"),
        Index("ix_deployments_environment_id_id", "environment_id", "id"),
    )

    org_id: Mapped[uuid.UUID] = mapped_column(Uuid)
    project_id: Mapped[uuid.UUID] = mapped_column(Uuid)
    environment_id: Mapped[uuid.UUID] = mapped_column(
        Uuid, ForeignKey("environments.id", ondelete="CASCADE")
    )
    release_id: Mapped[uuid.UUID] = mapped_column(
        Uuid, ForeignKey("releases.id", ondelete="CASCADE")
    )
    kind: Mapped[str] = mapped_column(String(20))
    status: Mapped[str] = mapped_column(String(20))
    workflow_id: Mapped[str | None] = mapped_column(String(100))
    container: Mapped[str | None] = mapped_column(String(120))
    error: Mapped[str | None] = mapped_column(String(2000))
    requested_by_user_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid, ForeignKey("users.id", ondelete="SET NULL")
    )
    decided_by_user_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid, ForeignKey("users.id", ondelete="SET NULL")
    )
    decided_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class EnvironmentRuntime(TimestampMixin, Base):
    """What currently runs for an environment. Row-level security: tenant-scoped."""

    __tablename__ = "environment_runtime"

    environment_id: Mapped[uuid.UUID] = mapped_column(
        Uuid, ForeignKey("environments.id", ondelete="CASCADE"), primary_key=True
    )
    org_id: Mapped[uuid.UUID] = mapped_column(Uuid)
    live_release_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid, ForeignKey("releases.id", ondelete="SET NULL")
    )
    live_deployment_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid, ForeignKey("deployments.id", ondelete="SET NULL")
    )
    container: Mapped[str | None] = mapped_column(String(120))
    url: Mapped[str | None] = mapped_column(String(300))
