from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any

from sqlalchemy import CheckConstraint, DateTime, ForeignKey, Index, Integer, String, Uuid
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from nimbora.core.db import Base, CreatedAtMixin, IdMixin

SEVERITIES = ("critical", "high", "medium", "low", "unknown")


class ImageScan(IdMixin, CreatedAtMixin, Base):
    """One Trivy scan of a build's image. The latest per build counts. RLS: tenant-scoped."""

    __tablename__ = "image_scans"
    __table_args__ = (
        CheckConstraint("status IN ('queued', 'running', 'succeeded', 'failed')", name="status"),
        Index("ix_image_scans_org_id_build_id_created_at", "org_id", "build_id", "created_at"),
        Index("ix_image_scans_org_id_image_digest", "org_id", "image_digest"),
    )

    org_id: Mapped[uuid.UUID] = mapped_column(
        Uuid, ForeignKey("organizations.id", ondelete="CASCADE")
    )
    project_id: Mapped[uuid.UUID] = mapped_column(Uuid)
    build_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("builds.id", ondelete="CASCADE"))
    image_digest: Mapped[str] = mapped_column(String(71))
    trigger: Mapped[str] = mapped_column(String(20))  # build, manual, schedule
    status: Mapped[str] = mapped_column(String(20), default="queued")
    critical: Mapped[int] = mapped_column(Integer, default=0)
    high: Mapped[int] = mapped_column(Integer, default=0)
    medium: Mapped[int] = mapped_column(Integer, default=0)
    low: Mapped[int] = mapped_column(Integer, default=0)
    unknown: Mapped[int] = mapped_column(Integer, default=0)
    findings: Mapped[list[dict[str, Any]]] = mapped_column(JSONB, default=list, server_default="[]")
    findings_total: Mapped[int] = mapped_column(Integer, default=0)
    scanner_version: Mapped[str | None] = mapped_column(String(40))
    db_updated_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    error: Mapped[str | None] = mapped_column(String(500))
    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
