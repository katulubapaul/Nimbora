from __future__ import annotations

import uuid

from sqlalchemy import (
    Boolean,
    CheckConstraint,
    ForeignKey,
    ForeignKeyConstraint,
    Index,
    LargeBinary,
    String,
    Text,
    UniqueConstraint,
    Uuid,
)
from sqlalchemy.orm import Mapped, mapped_column

from nimbora.core.db import Base, CreatedAtMixin, IdMixin, TimestampMixin


class OrgDataKey(CreatedAtMixin, Base):
    """The organization's data key, wrapped by the instance key. RLS: tenant-scoped."""

    __tablename__ = "org_data_keys"

    org_id: Mapped[uuid.UUID] = mapped_column(
        Uuid, ForeignKey("organizations.id", ondelete="CASCADE"), primary_key=True
    )
    kek_id: Mapped[str] = mapped_column(String(16))
    wrapped_key: Mapped[bytes] = mapped_column(LargeBinary(64))


class EnvironmentVariable(IdMixin, TimestampMixin, Base):
    """One variable. Secrets keep only ``ciphertext``; plain variables only ``value``.
    RLS: tenant-scoped."""

    __tablename__ = "environment_variables"
    __table_args__ = (
        UniqueConstraint("environment_id", "name"),
        Index("ix_environment_variables_org_id_id", "org_id", "id"),
        CheckConstraint(
            "(secret AND value IS NULL AND ciphertext IS NOT NULL) "
            "OR (NOT secret AND ciphertext IS NULL AND value IS NOT NULL)",
            name="value_or_ciphertext",
        ),
        ForeignKeyConstraint(
            ["project_id", "org_id"],
            ["projects.id", "projects.org_id"],
            ondelete="CASCADE",
            name="fk_environment_variables_project_id_org_id_projects",
        ),
    )

    org_id: Mapped[uuid.UUID] = mapped_column(Uuid)
    project_id: Mapped[uuid.UUID] = mapped_column(Uuid)
    environment_id: Mapped[uuid.UUID] = mapped_column(
        Uuid, ForeignKey("environments.id", ondelete="CASCADE")
    )
    name: Mapped[str] = mapped_column(String(128))
    secret: Mapped[bool] = mapped_column(Boolean)
    value: Mapped[str | None] = mapped_column(Text)
    ciphertext: Mapped[bytes | None] = mapped_column(LargeBinary)
    updated_by_user_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid, ForeignKey("users.id", ondelete="SET NULL")
    )
