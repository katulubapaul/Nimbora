"""AI explanations; organizations.ai_enabled. RLS.

Revision ID: 0016
Revises: 0015
Create Date: 2027-08-15
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

from nimbora.core.config import Settings

revision: str = "0016"
down_revision: str | None = "0015"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

CURRENT_ORG = "nullif(current_setting('nimbora.org_id', true), '')::uuid"


def upgrade() -> None:
    op.add_column(
        "organizations",
        sa.Column("ai_enabled", sa.Boolean(), server_default=sa.false(), nullable=False),
    )
    op.create_table(
        "ai_explanations",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column(
            "org_id",
            sa.Uuid(),
            sa.ForeignKey("organizations.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("project_id", sa.Uuid(), nullable=False),
        sa.Column("target_type", sa.String(20), nullable=False),
        sa.Column("target_id", sa.Uuid(), nullable=False),
        sa.Column("status", sa.String(20), nullable=False),
        sa.Column("content", sa.Text(), nullable=True),
        sa.Column("provider", sa.String(20), nullable=True),
        sa.Column("model", sa.String(200), nullable=True),
        sa.Column("input_chars", sa.Integer(), nullable=False),
        sa.Column("redactions", sa.Integer(), nullable=False),
        sa.Column("error", sa.String(500), nullable=True),
        sa.Column(
            "requested_by_user_id",
            sa.Uuid(),
            sa.ForeignKey("users.id", ondelete="SET NULL"),
            nullable=True,
        ),
        sa.Column("finished_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
        sa.CheckConstraint("target_type IN ('build', 'deployment')", name="target_type"),
        sa.CheckConstraint("status IN ('queued', 'running', 'succeeded', 'failed')", name="status"),
    )
    op.create_index(
        "ix_ai_explanations_org_id_target",
        "ai_explanations",
        ["org_id", "target_type", "target_id"],
    )
    op.execute("ALTER TABLE ai_explanations ENABLE ROW LEVEL SECURITY")
    op.execute("ALTER TABLE ai_explanations FORCE ROW LEVEL SECURITY")
    op.execute(
        "CREATE POLICY tenant_isolation ON ai_explanations "
        f"USING (org_id = {CURRENT_ORG}) WITH CHECK (org_id = {CURRENT_ORG})"
    )
    app_role = Settings().database_app_role
    if app_role:
        op.execute(f'GRANT SELECT, INSERT, UPDATE, DELETE ON ai_explanations TO "{app_role}"')


def downgrade() -> None:
    op.drop_table("ai_explanations")
    op.drop_column("organizations", "ai_enabled")
