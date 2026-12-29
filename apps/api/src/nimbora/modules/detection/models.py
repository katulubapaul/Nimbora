from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any

from sqlalchemy import (
    CheckConstraint,
    DateTime,
    ForeignKey,
    ForeignKeyConstraint,
    Index,
    String,
    Uuid,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from nimbora.core.db import Base, IdMixin, TimestampMixin


class AppDetection(IdMixin, TimestampMixin, Base):
    """Row-level security: tenant-scoped."""

    __tablename__ = "app_detections"
    __table_args__ = (
        ForeignKeyConstraint(
            ["project_id", "org_id"],
            ["projects.id", "projects.org_id"],
            ondelete="CASCADE",
            name="fk_app_detections_project_id_org_id_projects",
        ),
        CheckConstraint("status IN ('pending', 'running', 'succeeded', 'failed')", name="status"),
        Index("ix_app_detections_project_id_id", "project_id", "id"),
    )

    org_id: Mapped[uuid.UUID] = mapped_column(Uuid)
    project_id: Mapped[uuid.UUID] = mapped_column(Uuid)
    snapshot_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid, ForeignKey("source_snapshots.id", ondelete="SET NULL")
    )
    status: Mapped[str] = mapped_column(String(20), default="pending")
    requested_ref: Mapped[str | None] = mapped_column(String(255))
    root_directory: Mapped[str] = mapped_column(String(255), default="")
    workflow_id: Mapped[str | None] = mapped_column(String(100))
    detector_version: Mapped[str | None] = mapped_column(String(20))
    result: Mapped[dict[str, Any] | None] = mapped_column(JSONB)
    error: Mapped[str | None] = mapped_column(String(500))
    confirmed_spec: Mapped[dict[str, Any] | None] = mapped_column(JSONB)
    confirmed_by_user_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid, ForeignKey("users.id", ondelete="SET NULL")
    )
    confirmed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    created_by_user_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid, ForeignKey("users.id", ondelete="SET NULL")
    )
