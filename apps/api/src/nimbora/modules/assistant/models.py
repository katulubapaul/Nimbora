from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any

from sqlalchemy import (
    Boolean,
    CheckConstraint,
    DateTime,
    ForeignKey,
    ForeignKeyConstraint,
    Index,
    Integer,
    LargeBinary,
    String,
    Text,
    Uuid,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from nimbora.core.db import Base, CreatedAtMixin, IdMixin, TimestampMixin

TURN_STATUSES = "status IN ('queued', 'running', 'succeeded', 'failed')"
PROPOSAL_KINDS = (
    "kind IN ('set_variable', 'delete_variable', 'rollback', 'database_size', "
    "'create_alert_rule', 'app_size')"
)
PROPOSAL_STATUSES = "status IN ('open', 'approved', 'rejected')"


class Explanation(IdMixin, CreatedAtMixin, Base):
    """An AI explanation of a failed build or deployment. The prompt is not stored.
    RLS: tenant-scoped."""

    __tablename__ = "ai_explanations"
    __table_args__ = (
        CheckConstraint("target_type IN ('build', 'deployment')", name="target_type"),
        CheckConstraint("status IN ('queued', 'running', 'succeeded', 'failed')", name="status"),
        Index("ix_ai_explanations_org_id_target", "org_id", "target_type", "target_id"),
    )

    org_id: Mapped[uuid.UUID] = mapped_column(
        Uuid, ForeignKey("organizations.id", ondelete="CASCADE")
    )
    project_id: Mapped[uuid.UUID] = mapped_column(Uuid)
    target_type: Mapped[str] = mapped_column(String(20))
    target_id: Mapped[uuid.UUID] = mapped_column(Uuid)
    status: Mapped[str] = mapped_column(String(20), default="queued")
    content: Mapped[str | None] = mapped_column(Text)
    provider: Mapped[str | None] = mapped_column(String(20))
    model: Mapped[str | None] = mapped_column(String(200))
    input_chars: Mapped[int] = mapped_column(Integer, default=0)
    redactions: Mapped[int] = mapped_column(Integer, default=0)
    error: Mapped[str | None] = mapped_column(String(500))
    requested_by_user_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid, ForeignKey("users.id", ondelete="SET NULL")
    )
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


def _project_fk(table: str) -> ForeignKeyConstraint:
    return ForeignKeyConstraint(
        ["project_id", "org_id"], ["projects.id", "projects.org_id"], ondelete="CASCADE",
        name=f"fk_{table}_project_id_org_id_projects",
    )  # fmt: skip


class Conversation(IdMixin, TimestampMixin, Base):
    """An assistant conversation about one environment. RLS: tenant-scoped."""

    __tablename__ = "ai_conversations"
    __table_args__ = (
        _project_fk("ai_conversations"),
        Index("ix_ai_conversations_org_id_environment_id", "org_id", "environment_id"),
    )

    org_id: Mapped[uuid.UUID] = mapped_column(Uuid)
    project_id: Mapped[uuid.UUID] = mapped_column(Uuid)
    environment_id: Mapped[uuid.UUID] = mapped_column(
        Uuid, ForeignKey("environments.id", ondelete="CASCADE")
    )
    title: Mapped[str] = mapped_column(String(120))
    created_by_user_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid, ForeignKey("users.id", ondelete="SET NULL")
    )


class Turn(IdMixin, CreatedAtMixin, Base):
    """One question and its answer. ``tool_calls`` lists what the model looked at or proposed
    (name, arguments, short outcome); tool results and prompts are not stored.
    RLS: tenant-scoped."""

    __tablename__ = "ai_turns"
    __table_args__ = (
        CheckConstraint(TURN_STATUSES, name="status"),
        Index("ix_ai_turns_conversation_id", "conversation_id"),
        Index("ix_ai_turns_org_id_created_at", "org_id", "created_at"),
    )

    org_id: Mapped[uuid.UUID] = mapped_column(
        Uuid, ForeignKey("organizations.id", ondelete="CASCADE")
    )
    conversation_id: Mapped[uuid.UUID] = mapped_column(
        Uuid, ForeignKey("ai_conversations.id", ondelete="CASCADE")
    )
    question: Mapped[str] = mapped_column(Text)
    status: Mapped[str] = mapped_column(String(20), default="queued")
    answer: Mapped[str | None] = mapped_column(Text)
    tool_calls: Mapped[list[dict[str, Any]]] = mapped_column(JSONB, default=list)
    permissions: Mapped[list[str]] = mapped_column(JSONB, default=list)  # the asker's, when asked
    provider: Mapped[str | None] = mapped_column(String(20))
    model: Mapped[str | None] = mapped_column(String(200))
    input_chars: Mapped[int] = mapped_column(Integer, default=0)
    redactions: Mapped[int] = mapped_column(Integer, default=0)
    error: Mapped[str | None] = mapped_column(String(500))
    requested_by_user_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid, ForeignKey("users.id", ondelete="SET NULL")
    )
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class Proposal(IdMixin, CreatedAtMixin, Base):
    """A change the assistant proposed. Nothing happens until a person approves it; approval
    runs the change through the normal service code. RLS: tenant-scoped."""

    __tablename__ = "ai_proposals"
    __table_args__ = (
        _project_fk("ai_proposals"),
        CheckConstraint(PROPOSAL_KINDS, name="kind"),
        CheckConstraint(PROPOSAL_STATUSES, name="status"),
        Index("ix_ai_proposals_org_id_environment_id_status", "org_id", "environment_id", "status"),
    )

    org_id: Mapped[uuid.UUID] = mapped_column(Uuid)
    project_id: Mapped[uuid.UUID] = mapped_column(Uuid)
    environment_id: Mapped[uuid.UUID] = mapped_column(
        Uuid, ForeignKey("environments.id", ondelete="CASCADE")
    )
    conversation_id: Mapped[uuid.UUID] = mapped_column(
        Uuid, ForeignKey("ai_conversations.id", ondelete="CASCADE")
    )
    turn_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("ai_turns.id", ondelete="CASCADE"))
    kind: Mapped[str] = mapped_column(String(30))
    payload: Mapped[dict[str, Any]] = mapped_column(JSONB, default=dict)  # validated
    reason: Mapped[str] = mapped_column(String(1000), default="")  # the model's, untrusted
    status: Mapped[str] = mapped_column(String(20), default="open")
    result: Mapped[dict[str, Any]] = mapped_column(JSONB, default=dict)
    error: Mapped[str | None] = mapped_column(String(500))  # the last failed approval
    proposed_for_user_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid, ForeignKey("users.id", ondelete="SET NULL")
    )
    decided_by_user_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid, ForeignKey("users.id", ondelete="SET NULL")
    )
    decided_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    # Applied under the organization's auto-approval policy instead of by a person.
    auto_approved: Mapped[bool] = mapped_column(Boolean, default=False, server_default="false")
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))


class OrgAiEndpoint(TimestampMixin, Base):
    """An organization's own OpenAI-compatible endpoint (Phase 6d). The URL and key are sealed
    with the organization's data key; ``host`` and ``model`` are kept for display.
    RLS: tenant-scoped."""

    __tablename__ = "org_ai_endpoints"

    org_id: Mapped[uuid.UUID] = mapped_column(
        Uuid, ForeignKey("organizations.id", ondelete="CASCADE"), primary_key=True
    )
    host: Mapped[str] = mapped_column(String(255))
    model: Mapped[str] = mapped_column(String(200))
    url_ciphertext: Mapped[bytes] = mapped_column(LargeBinary)
    key_ciphertext: Mapped[bytes | None] = mapped_column(LargeBinary)
    updated_by_user_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid, ForeignKey("users.id", ondelete="SET NULL")
    )
