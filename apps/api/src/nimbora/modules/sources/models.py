from __future__ import annotations

import uuid
from datetime import datetime

from sqlalchemy import (
    BigInteger,
    CheckConstraint,
    DateTime,
    ForeignKey,
    ForeignKeyConstraint,
    Index,
    String,
    Uuid,
)
from sqlalchemy.orm import Mapped, mapped_column

from nimbora.core.db import Base, CreatedAtMixin, IdMixin, TimestampMixin


class GitHubInstallation(IdMixin, TimestampMixin, Base):
    """No RLS: webhooks look installations up before any tenant is known."""

    __tablename__ = "github_installations"
    __table_args__ = (
        CheckConstraint("status IN ('active', 'suspended', 'deleted')", name="status"),
        Index("ix_github_installations_org_id", "org_id"),
    )

    org_id: Mapped[uuid.UUID] = mapped_column(
        Uuid, ForeignKey("organizations.id", ondelete="CASCADE")
    )
    installation_id: Mapped[int] = mapped_column(BigInteger, unique=True)
    account_login: Mapped[str] = mapped_column(String(100))
    account_type: Mapped[str] = mapped_column(String(20))
    status: Mapped[str] = mapped_column(String(20), default="active")
    linked_by_user_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid, ForeignKey("users.id", ondelete="SET NULL")
    )


class WebhookDelivery(IdMixin, Base):
    """Instance-level record of received webhooks (replay protection and debugging)."""

    __tablename__ = "webhook_deliveries"

    provider: Mapped[str] = mapped_column(String(20))
    delivery_id: Mapped[str] = mapped_column(String(100), unique=True)
    event: Mapped[str] = mapped_column(String(50))
    action: Mapped[str | None] = mapped_column(String(50))
    installation_id: Mapped[int | None] = mapped_column(BigInteger)
    status: Mapped[str] = mapped_column(String(20))
    received_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    processed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class ProjectSource(IdMixin, TimestampMixin, Base):
    """Row-level security: tenant-scoped."""

    __tablename__ = "project_sources"
    __table_args__ = (
        ForeignKeyConstraint(
            ["project_id", "org_id"],
            ["projects.id", "projects.org_id"],
            ondelete="CASCADE",
            name="fk_project_sources_project_id_org_id_projects",
        ),
        CheckConstraint("kind IN ('github', 'upload')", name="kind"),
        CheckConstraint(
            # installation_ref may be NULL: the installation was unlinked and the source is
            # disconnected until a new installation is chosen.
            "kind <> 'github' OR (repository_id IS NOT NULL "
            "AND repository_full_name IS NOT NULL AND branch IS NOT NULL)",
            name="github_fields",
        ),
        Index("ix_project_sources_repository_id", "repository_id"),
    )

    org_id: Mapped[uuid.UUID] = mapped_column(Uuid)
    project_id: Mapped[uuid.UUID] = mapped_column(Uuid, unique=True)
    kind: Mapped[str] = mapped_column(String(20))
    installation_ref: Mapped[uuid.UUID | None] = mapped_column(
        Uuid, ForeignKey("github_installations.id", ondelete="SET NULL")
    )
    repository_id: Mapped[int | None] = mapped_column(BigInteger)
    repository_full_name: Mapped[str | None] = mapped_column(String(200))
    branch: Mapped[str | None] = mapped_column(String(255))
    root_directory: Mapped[str] = mapped_column(String(255), default="")
    last_push_sha: Mapped[str | None] = mapped_column(String(40))
    last_push_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class SourceSnapshot(IdMixin, CreatedAtMixin, Base):
    """Row-level security: tenant-scoped. Immutable once written."""

    __tablename__ = "source_snapshots"
    __table_args__ = (
        ForeignKeyConstraint(
            ["project_id", "org_id"],
            ["projects.id", "projects.org_id"],
            ondelete="CASCADE",
            name="fk_source_snapshots_project_id_org_id_projects",
        ),
        CheckConstraint("kind IN ('github', 'upload')", name="kind"),
        Index("ix_source_snapshots_project_id_id", "project_id", "id"),
    )

    org_id: Mapped[uuid.UUID] = mapped_column(Uuid)
    project_id: Mapped[uuid.UUID] = mapped_column(Uuid)
    kind: Mapped[str] = mapped_column(String(20))
    ref: Mapped[str | None] = mapped_column(String(255))
    commit_sha: Mapped[str | None] = mapped_column(String(40))
    artifact_key: Mapped[str] = mapped_column(String(300))
    size_bytes: Mapped[int] = mapped_column(BigInteger)
    sha256: Mapped[str] = mapped_column(String(64))
    original_filename: Mapped[str | None] = mapped_column(String(255))
    created_by_user_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid, ForeignKey("users.id", ondelete="SET NULL")
    )
