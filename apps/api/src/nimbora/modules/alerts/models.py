from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any

from sqlalchemy import (
    Boolean,
    CheckConstraint,
    DateTime,
    Float,
    ForeignKey,
    ForeignKeyConstraint,
    Index,
    Integer,
    LargeBinary,
    String,
    UniqueConstraint,
    Uuid,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from nimbora.core.db import Base, CreatedAtMixin, IdMixin, TimestampMixin

METRICS = ("down", "cpu", "memory", "errors_5xx", "latency", "cost", "vulnerabilities")
STATES = ("ok", "firing")


class NotificationChannel(IdMixin, TimestampMixin, Base):
    """Where alerts go. Webhook URLs and signing secrets are envelope-encrypted (Phase 5a keys).
    RLS: tenant-scoped."""

    __tablename__ = "notification_channels"
    __table_args__ = (
        UniqueConstraint("org_id", "name"),
        CheckConstraint("kind IN ('email', 'webhook')", name="kind"),
        CheckConstraint(
            "(kind = 'webhook') = "
            "(webhook_ciphertext IS NOT NULL AND secret_ciphertext IS NOT NULL)",
            name="webhook_fields",
        ),
    )

    org_id: Mapped[uuid.UUID] = mapped_column(
        Uuid, ForeignKey("organizations.id", ondelete="CASCADE")
    )
    name: Mapped[str] = mapped_column(String(100))
    kind: Mapped[str] = mapped_column(String(10))
    recipients: Mapped[list[str]] = mapped_column(JSONB, default=list)  # email: member user IDs
    webhook_host: Mapped[str | None] = mapped_column(String(253))  # shown; the URL is not
    webhook_ciphertext: Mapped[bytes | None] = mapped_column(LargeBinary)
    secret_ciphertext: Mapped[bytes | None] = mapped_column(LargeBinary)
    enabled: Mapped[bool] = mapped_column(Boolean, default=True)
    last_sent_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    last_error: Mapped[str | None] = mapped_column(String(500))
    created_by_user_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid, ForeignKey("users.id", ondelete="SET NULL")
    )


class AlertRule(IdMixin, TimestampMixin, Base):
    """One condition on an environment's metric. State lives here. RLS: tenant-scoped."""

    __tablename__ = "alert_rules"
    __table_args__ = (
        CheckConstraint("metric IN (" + ", ".join(f"'{m}'" for m in METRICS) + ")", name="metric"),
        CheckConstraint("state IN ('ok', 'firing')", name="state"),
        CheckConstraint("duration_minutes BETWEEN 1 AND 60", name="duration"),
        Index("ix_alert_rules_org_id_environment_id", "org_id", "environment_id"),
        ForeignKeyConstraint(
            ["project_id", "org_id"],
            ["projects.id", "projects.org_id"],
            ondelete="CASCADE",
            name="fk_alert_rules_project_id_org_id_projects",
        ),
    )

    org_id: Mapped[uuid.UUID] = mapped_column(Uuid)
    project_id: Mapped[uuid.UUID] = mapped_column(Uuid)
    environment_id: Mapped[uuid.UUID] = mapped_column(
        Uuid, ForeignKey("environments.id", ondelete="CASCADE")
    )
    name: Mapped[str] = mapped_column(String(100))
    metric: Mapped[str] = mapped_column(String(20))
    threshold: Mapped[float] = mapped_column(Float)
    duration_minutes: Mapped[int] = mapped_column(Integer)
    channel_ids: Mapped[list[str]] = mapped_column(JSONB, default=list)
    enabled: Mapped[bool] = mapped_column(Boolean, default=True)
    state: Mapped[str] = mapped_column(String(10), default="ok")
    breach_since: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    last_value: Mapped[float | None] = mapped_column(Float)
    last_checked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    last_error: Mapped[str | None] = mapped_column(String(500))


class AlertEvent(IdMixin, CreatedAtMixin, Base):
    """A rule started or stopped firing. RLS: tenant-scoped."""

    __tablename__ = "alert_events"
    __table_args__ = (
        CheckConstraint("state IN ('firing', 'resolved')", name="state"),
        Index(
            "ix_alert_events_org_id_environment_id_created_at",
            "org_id",
            "environment_id",
            "created_at",
        ),
    )

    org_id: Mapped[uuid.UUID] = mapped_column(
        Uuid, ForeignKey("organizations.id", ondelete="CASCADE")
    )
    environment_id: Mapped[uuid.UUID] = mapped_column(
        Uuid, ForeignKey("environments.id", ondelete="CASCADE")
    )
    rule_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid, ForeignKey("alert_rules.id", ondelete="SET NULL")
    )
    rule_name: Mapped[str] = mapped_column(String(100))
    state: Mapped[str] = mapped_column(String(10))
    value: Mapped[float | None] = mapped_column(Float)
    message: Mapped[str] = mapped_column(String(500))
    # [{channel_id, ok, error, at}], one entry per channel once it was tried
    deliveries: Mapped[list[dict[str, Any]]] = mapped_column(
        JSONB, default=list, server_default="[]"
    )
