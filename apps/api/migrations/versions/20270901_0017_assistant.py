"""Assistant conversations, turns, and proposals. RLS.

Revision ID: 0017
Revises: 0016
Create Date: 2027-09-01
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

from nimbora.core.config import Settings

revision: str = "0017"
down_revision: str | None = "0016"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

CURRENT_ORG = "nullif(current_setting('nimbora.org_id', true), '')::uuid"
TABLES = ("ai_conversations", "ai_turns", "ai_proposals")


def _created() -> sa.Column:  # type: ignore[type-arg]
    return sa.Column(
        "created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
    )


def _user(name: str) -> sa.Column:  # type: ignore[type-arg]
    return sa.Column(name, sa.Uuid(), sa.ForeignKey("users.id", ondelete="SET NULL"), nullable=True)


def _environment() -> sa.Column:  # type: ignore[type-arg]
    return sa.Column(
        "environment_id",
        sa.Uuid(),
        sa.ForeignKey("environments.id", ondelete="CASCADE"),
        nullable=False,
    )


def _project_fk(table: str) -> sa.ForeignKeyConstraint:
    return sa.ForeignKeyConstraint(
        ["project_id", "org_id"],
        ["projects.id", "projects.org_id"],
        ondelete="CASCADE",
        name=f"fk_{table}_project_id_org_id_projects",
    )


def upgrade() -> None:
    op.create_table(
        "ai_conversations",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("org_id", sa.Uuid(), nullable=False),
        sa.Column("project_id", sa.Uuid(), nullable=False),
        _environment(),
        sa.Column("title", sa.String(120), nullable=False),
        _user("created_by_user_id"),
        _created(),
        sa.Column(
            "updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
        _project_fk("ai_conversations"),
    )
    op.create_index(
        "ix_ai_conversations_org_id_environment_id",
        "ai_conversations",
        ["org_id", "environment_id"],
    )
    op.create_table(
        "ai_turns",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column(
            "org_id",
            sa.Uuid(),
            sa.ForeignKey("organizations.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column(
            "conversation_id",
            sa.Uuid(),
            sa.ForeignKey("ai_conversations.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("question", sa.Text(), nullable=False),
        sa.Column("status", sa.String(20), nullable=False),
        sa.Column("answer", sa.Text(), nullable=True),
        sa.Column("tool_calls", postgresql.JSONB(), nullable=False),
        sa.Column("permissions", postgresql.JSONB(), nullable=False),
        sa.Column("provider", sa.String(20), nullable=True),
        sa.Column("model", sa.String(200), nullable=True),
        sa.Column("input_chars", sa.Integer(), nullable=False),
        sa.Column("redactions", sa.Integer(), nullable=False),
        sa.Column("error", sa.String(500), nullable=True),
        _user("requested_by_user_id"),
        sa.Column("finished_at", sa.DateTime(timezone=True), nullable=True),
        _created(),
        sa.CheckConstraint("status IN ('queued', 'running', 'succeeded', 'failed')", name="status"),
    )
    op.create_index("ix_ai_turns_conversation_id", "ai_turns", ["conversation_id"])
    op.create_index("ix_ai_turns_org_id_created_at", "ai_turns", ["org_id", "created_at"])
    op.create_table(
        "ai_proposals",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("org_id", sa.Uuid(), nullable=False),
        sa.Column("project_id", sa.Uuid(), nullable=False),
        _environment(),
        sa.Column(
            "conversation_id",
            sa.Uuid(),
            sa.ForeignKey("ai_conversations.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column(
            "turn_id", sa.Uuid(), sa.ForeignKey("ai_turns.id", ondelete="CASCADE"), nullable=False
        ),
        sa.Column("kind", sa.String(30), nullable=False),
        sa.Column("payload", postgresql.JSONB(), nullable=False),
        sa.Column("reason", sa.String(1000), nullable=False),
        sa.Column("status", sa.String(20), nullable=False),
        sa.Column("result", postgresql.JSONB(), nullable=False),
        sa.Column("error", sa.String(500), nullable=True),
        _user("proposed_for_user_id"),
        _user("decided_by_user_id"),
        sa.Column("decided_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        _created(),
        _project_fk("ai_proposals"),
        sa.CheckConstraint(
            "kind IN ('set_variable', 'delete_variable', 'rollback', 'database_size')",
            name="kind",
        ),
        sa.CheckConstraint("status IN ('open', 'approved', 'rejected')", name="status"),
    )
    op.create_index(
        "ix_ai_proposals_org_id_environment_id_status",
        "ai_proposals",
        ["org_id", "environment_id", "status"],
    )
    app_role = Settings().database_app_role
    for table in TABLES:
        op.execute(f"ALTER TABLE {table} ENABLE ROW LEVEL SECURITY")
        op.execute(f"ALTER TABLE {table} FORCE ROW LEVEL SECURITY")
        op.execute(
            f"CREATE POLICY tenant_isolation ON {table} "
            f"USING (org_id = {CURRENT_ORG}) WITH CHECK (org_id = {CURRENT_ORG})"
        )
        if app_role:
            op.execute(f'GRANT SELECT, INSERT, UPDATE, DELETE ON {table} TO "{app_role}"')


def downgrade() -> None:
    for table in reversed(TABLES):
        op.drop_table(table)
