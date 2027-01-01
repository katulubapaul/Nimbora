from __future__ import annotations

import uuid
from datetime import date, datetime

from sqlalchemy import (
    BigInteger,
    Boolean,
    Date,
    DateTime,
    Float,
    ForeignKey,
    Index,
    String,
    UniqueConstraint,
    Uuid,
)
from sqlalchemy.orm import Mapped, mapped_column

from nimbora.core.db import Base, TimestampMixin

UNATTRIBUTED = "-"  # cost in the account without the nimbora-stack tag


class CostEntry(Base):
    """One day's cost of one stack (or the rest of the account). RLS: tenant-scoped."""

    __tablename__ = "cost_entries"
    __table_args__ = (
        UniqueConstraint("connection_id", "day", "stack_key"),
        Index("ix_cost_entries_org_id_environment_id_day", "org_id", "environment_id", "day"),
    )

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    org_id: Mapped[uuid.UUID] = mapped_column(
        Uuid, ForeignKey("organizations.id", ondelete="CASCADE")
    )
    connection_id: Mapped[uuid.UUID] = mapped_column(
        Uuid, ForeignKey("cloud_connections.id", ondelete="CASCADE")
    )
    day: Mapped[date] = mapped_column(Date)
    stack_key: Mapped[str] = mapped_column(String(40))  # stack ID hex, or UNATTRIBUTED
    stack_kind: Mapped[str | None] = mapped_column(String(20))  # None: not a Nimbora stack
    environment_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid, ForeignKey("environments.id", ondelete="SET NULL")
    )
    amount: Mapped[float] = mapped_column(Float)
    currency: Mapped[str] = mapped_column(String(3))
    estimated: Mapped[bool] = mapped_column(Boolean, default=False)


class CostSync(TimestampMixin, Base):
    """When a connection's costs were last read, and whether AWS reports the tag."""

    __tablename__ = "cost_syncs"

    connection_id: Mapped[uuid.UUID] = mapped_column(
        Uuid, ForeignKey("cloud_connections.id", ondelete="CASCADE"), primary_key=True
    )
    org_id: Mapped[uuid.UUID] = mapped_column(
        Uuid, ForeignKey("organizations.id", ondelete="CASCADE")
    )
    status: Mapped[str] = mapped_column(String(20), default="never")  # never/running/ok/failed
    refreshed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    tag_status: Mapped[str] = mapped_column(
        String(20), default="unknown"
    )  # active/inactive/unknown
    error: Mapped[str | None] = mapped_column(String(500))
