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
    UniqueConstraint,
    Uuid,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from nimbora.core.db import Base, CreatedAtMixin, IdMixin, TimestampMixin

CERTIFICATE_STATUSES = (
    "requesting",  # row created; the worker has not asked ACM yet
    "pending_validation",  # waiting for the DNS validation records
    "issued",
    "failed",  # ACM refused or timed out (see error)
    "retiring",  # superseded or detached; the worker deletes it from ACM
    "deleted",
)


class Domain(IdMixin, CreatedAtMixin, Base):
    """A name the environment should answer to. RLS: tenant-scoped."""

    __tablename__ = "domains"
    __table_args__ = (
        UniqueConstraint("org_id", "hostname"),  # one environment per name in an organization
        Index("ix_domains_org_id_environment_id", "org_id", "environment_id"),
        ForeignKeyConstraint(
            ["project_id", "org_id"],
            ["projects.id", "projects.org_id"],
            ondelete="CASCADE",
            name="fk_domains_project_id_org_id_projects",
        ),
    )

    org_id: Mapped[uuid.UUID] = mapped_column(Uuid)
    project_id: Mapped[uuid.UUID] = mapped_column(Uuid)
    environment_id: Mapped[uuid.UUID] = mapped_column(
        Uuid, ForeignKey("environments.id", ondelete="CASCADE")
    )
    hostname: Mapped[str] = mapped_column(String(253))
    created_by_user_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid, ForeignKey("users.id", ondelete="SET NULL")
    )


class Certificate(IdMixin, TimestampMixin, Base):
    """An ACM certificate Nimbora requested for an environment's names. RLS: tenant-scoped."""

    __tablename__ = "certificates"
    __table_args__ = (
        CheckConstraint(
            "status IN (" + ", ".join(f"'{s}'" for s in CERTIFICATE_STATUSES) + ")", name="status"
        ),
        Index("ix_certificates_org_id_environment_id", "org_id", "environment_id"),
    )

    org_id: Mapped[uuid.UUID] = mapped_column(
        Uuid, ForeignKey("organizations.id", ondelete="CASCADE")
    )
    environment_id: Mapped[uuid.UUID] = mapped_column(
        Uuid, ForeignKey("environments.id", ondelete="CASCADE")
    )
    connection_id: Mapped[uuid.UUID] = mapped_column(
        Uuid, ForeignKey("cloud_connections.id", ondelete="RESTRICT")
    )
    region: Mapped[str] = mapped_column(String(20))
    hostnames: Mapped[list[str]] = mapped_column(JSONB)
    status: Mapped[str] = mapped_column(String(20), default="requesting")
    arn: Mapped[str | None] = mapped_column(String(2048))
    validation: Mapped[list[dict[str, Any]]] = mapped_column(
        JSONB, default=list, server_default="[]"
    )
    error: Mapped[str | None] = mapped_column(String(500))
    issued_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
