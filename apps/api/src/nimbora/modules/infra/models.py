from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any

from sqlalchemy import (
    Boolean,
    CheckConstraint,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    String,
    Uuid,
    false,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from nimbora.core.db import Base, CreatedAtMixin, IdMixin, TimestampMixin

PLAN_STATUSES = (
    "planning",
    "no_changes",
    "awaiting_approval",
    "applying",
    "applied",
    "failed",
    "rejected",
    "discarded",
    "expired",
)
OPEN_PLAN_STATUSES = ("planning", "awaiting_approval", "applying")


class InfraStack(IdMixin, TimestampMixin, Base):
    """One OpenTofu state: a module applied in one connection and region. RLS: tenant-scoped."""

    __tablename__ = "infra_stacks"
    __table_args__ = (
        # One network per connection and region; one service stack per environment; one
        # listener port per load balancer.
        Index(
            "uq_infra_stacks_network",
            "connection_id",
            "region",
            unique=True,
            postgresql_where=text("kind = 'network'"),
        ),
        Index(
            "uq_infra_stacks_service_env",
            "environment_id",
            unique=True,
            postgresql_where=text("kind = 'service'"),
        ),
        # An environment runs either as an app (service) or as a static site, never both.
        Index(
            "uq_infra_stacks_frontend_env",
            "environment_id",
            unique=True,
            postgresql_where=text("kind IN ('service', 'site')"),
        ),
        Index(
            "uq_infra_stacks_postgres_env",
            "environment_id",
            unique=True,
            postgresql_where=text("kind = 'postgres'"),
        ),
        Index(
            "uq_infra_stacks_service_port",
            "connection_id",
            "region",
            "listener_port",
            unique=True,
            postgresql_where=text("kind = 'service'"),
        ),
        Index("ix_infra_stacks_org_id_id", "org_id", "id"),
        CheckConstraint("kind IN ('network', 'service', 'postgres', 'site')", name="kind"),
        CheckConstraint(
            "drift_status IN ('unknown', 'in_sync', 'drifted', 'error')", name="drift_status"
        ),
        CheckConstraint(
            "(kind = 'network') = (environment_id IS NULL) "
            "AND (kind = 'service') = (listener_port IS NOT NULL)",
            name="service_fields",
        ),
        CheckConstraint("status IN ('empty', 'ready', 'failed', 'destroyed')", name="status"),
    )

    org_id: Mapped[uuid.UUID] = mapped_column(
        Uuid, ForeignKey("organizations.id", ondelete="CASCADE")
    )
    # RESTRICT: a connection cannot disappear while Nimbora still tracks state through it.
    connection_id: Mapped[uuid.UUID] = mapped_column(
        Uuid, ForeignKey("cloud_connections.id", ondelete="RESTRICT")
    )
    kind: Mapped[str] = mapped_column(String(20))
    region: Mapped[str] = mapped_column(String(20))
    # Stack name suffix shown to people: the region for networks, project-environment for
    # services ("network-eu-west-1", "service-web-production").
    label: Mapped[str] = mapped_column(String(100))
    # Service stacks only. RESTRICT: environments are deleted only after their stack is gone.
    environment_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid, ForeignKey("environments.id", ondelete="RESTRICT")
    )
    listener_port: Mapped[int | None] = mapped_column(Integer)
    status: Mapped[str] = mapped_column(String(20), default="empty")
    spec: Mapped[dict[str, Any]] = mapped_column(JSONB, default=dict)  # last applied inputs
    outputs: Mapped[dict[str, Any]] = mapped_column(JSONB, default=dict)
    state_key: Mapped[str] = mapped_column(String(200))
    last_applied_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    # Drift (Phase 4e): the last refresh-only comparison with AWS. Reported, never auto-fixed.
    drift_status: Mapped[str] = mapped_column(
        String(20), default="unknown", server_default="unknown"
    )
    drift: Mapped[list[dict[str, Any]]] = mapped_column(JSONB, default=list, server_default="[]")
    drift_checked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    drift_error: Mapped[str | None] = mapped_column(String(500))


class InfraPlan(IdMixin, CreatedAtMixin, Base):
    """A saved OpenTofu plan and its approval. RLS: tenant-scoped."""

    __tablename__ = "infra_plans"
    __table_args__ = (
        Index("ix_infra_plans_stack_id_id", "stack_id", "id"),
        # One open plan per stack, enforced by the database (no check-then-insert race).
        Index(
            "uq_infra_plans_open_per_stack",
            "stack_id",
            unique=True,
            postgresql_where=text("status IN ('planning', 'awaiting_approval', 'applying')"),
        ),
        CheckConstraint("operation IN ('apply', 'destroy')", name="operation"),
        CheckConstraint(
            "status IN ('planning', 'no_changes', 'awaiting_approval', 'applying', 'applied', "
            "'failed', 'rejected', 'discarded', 'expired')",
            name="status",
        ),
    )

    org_id: Mapped[uuid.UUID] = mapped_column(
        Uuid, ForeignKey("organizations.id", ondelete="CASCADE")
    )
    stack_id: Mapped[uuid.UUID] = mapped_column(
        Uuid, ForeignKey("infra_stacks.id", ondelete="CASCADE")
    )
    operation: Mapped[str] = mapped_column(String(20))
    status: Mapped[str] = mapped_column(String(20), default="planning")
    spec: Mapped[dict[str, Any]] = mapped_column(JSONB, default=dict)
    summary: Mapped[dict[str, Any] | None] = mapped_column(JSONB)
    plan_sha256: Mapped[str | None] = mapped_column(String(64))
    log_bytes: Mapped[int] = mapped_column(Integer, default=0)
    error: Mapped[str | None] = mapped_column(String(2000))
    workflow_id: Mapped[str | None] = mapped_column(String(100))
    requested_by_user_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid, ForeignKey("users.id", ondelete="SET NULL")
    )
    decided_by_user_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid, ForeignKey("users.id", ondelete="SET NULL")
    )
    self_approved: Mapped[bool] = mapped_column(Boolean, default=False, server_default=false())
    decided_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    # Set just before OpenTofu starts changing resources; a failure after it marks the stack.
    apply_started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
