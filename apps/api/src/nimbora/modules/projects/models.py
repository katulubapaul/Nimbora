from __future__ import annotations

import uuid

from sqlalchemy import (
    Boolean,
    CheckConstraint,
    ForeignKey,
    ForeignKeyConstraint,
    Integer,
    String,
    UniqueConstraint,
    Uuid,
    false,
)
from sqlalchemy.orm import Mapped, mapped_column

from nimbora.core.db import Base, IdMixin, TimestampMixin

SLUG_SQL_PATTERN = "^[a-z0-9]([a-z0-9-]{0,38}[a-z0-9])?$"


class Project(IdMixin, TimestampMixin, Base):
    """Row-level security: visible only when ``nimbora.org_id`` matches ``org_id``."""

    __tablename__ = "projects"
    __table_args__ = (
        UniqueConstraint("org_id", "slug"),
        # Target for the environments composite FK, which pins an environment to its project's org.
        UniqueConstraint("id", "org_id", name="uq_projects_id_org_id"),
        CheckConstraint(f"slug ~ '{SLUG_SQL_PATTERN}'", name="slug_format"),
    )

    org_id: Mapped[uuid.UUID] = mapped_column(
        Uuid, ForeignKey("organizations.id", ondelete="CASCADE")
    )
    slug: Mapped[str] = mapped_column(String(40))
    name: Mapped[str] = mapped_column(String(100))
    description: Mapped[str | None] = mapped_column(String(500))


class Environment(IdMixin, TimestampMixin, Base):
    """Row-level security: visible only when ``nimbora.org_id`` matches ``org_id``."""

    __tablename__ = "environments"
    __table_args__ = (
        UniqueConstraint("project_id", "name"),
        ForeignKeyConstraint(
            ["project_id", "org_id"],
            ["projects.id", "projects.org_id"],
            ondelete="CASCADE",
            name="fk_environments_project_id_org_id_projects",
        ),
        CheckConstraint(f"name ~ '{SLUG_SQL_PATTERN}'", name="name_format"),
        CheckConstraint("kind IN ('production', 'staging', 'preview', 'development')", name="kind"),
        CheckConstraint("app_size IN ('small', 'medium', 'large', 'xlarge')", name="app_size"),
        CheckConstraint("app_tasks BETWEEN 1 AND 4", name="app_tasks"),
    )

    org_id: Mapped[uuid.UUID] = mapped_column(
        Uuid, ForeignKey("organizations.id", ondelete="CASCADE")
    )
    project_id: Mapped[uuid.UUID] = mapped_column(Uuid)
    name: Mapped[str] = mapped_column(String(40))
    kind: Mapped[str] = mapped_column(String(20))
    protected: Mapped[bool] = mapped_column(Boolean, default=False, server_default=false())
    # Phase 5e: refuse releases whose latest image scan found critical vulnerabilities.
    block_critical: Mapped[bool] = mapped_column(Boolean, default=False, server_default=false())
    # Phase 6c: the app's size on ECS Fargate (core.app_sizes) and how many tasks run.
    app_size: Mapped[str] = mapped_column(String(10), default="small", server_default="small")
    app_tasks: Mapped[int] = mapped_column(Integer, default=1, server_default="1")
