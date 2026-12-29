"""Builds: one row per image build, RLS-scoped, with grants for the application role.

Revision ID: 0003
Revises: 0002
Create Date: 2027-02-01
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

from nimbora.core.config import Settings

revision: str = "0003"
down_revision: str | None = "0002"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

CURRENT_ORG = "nullif(current_setting('nimbora.org_id', true), '')::uuid"


def upgrade() -> None:
    op.create_table(
        "builds",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("org_id", sa.Uuid(), nullable=False),
        sa.Column("project_id", sa.Uuid(), nullable=False),
        sa.Column(
            "detection_id",
            sa.Uuid(),
            sa.ForeignKey("app_detections.id", ondelete="SET NULL"),
            nullable=True,
        ),
        sa.Column(
            "snapshot_id",
            sa.Uuid(),
            sa.ForeignKey("source_snapshots.id", ondelete="SET NULL"),
            nullable=True,
        ),
        sa.Column("status", sa.String(20), nullable=False),
        sa.Column("trigger", sa.String(20), nullable=False),
        sa.Column("ref", sa.String(255), nullable=True),
        sa.Column("commit_sha", sa.String(40), nullable=True),
        sa.Column("root_directory", sa.String(255), nullable=False),
        sa.Column("spec", postgresql.JSONB(), nullable=False),
        sa.Column("image_ref", sa.String(300), nullable=False),
        sa.Column("image_digest", sa.String(71), nullable=True),
        sa.Column("workflow_id", sa.String(100), nullable=True),
        sa.Column("log_key", sa.String(300), nullable=False),
        sa.Column("log_bytes", sa.BigInteger(), nullable=False),
        sa.Column("error", sa.String(500), nullable=True),
        sa.Column("started_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("finished_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column(
            "created_by_user_id",
            sa.Uuid(),
            sa.ForeignKey("users.id", ondelete="SET NULL"),
            nullable=True,
        ),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
        sa.Column(
            "updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
        sa.ForeignKeyConstraint(
            ["project_id", "org_id"],
            ["projects.id", "projects.org_id"],
            ondelete="CASCADE",
            name="fk_builds_project_id_org_id_projects",
        ),
        sa.CheckConstraint(
            "status IN ('queued', 'running', 'succeeded', 'failed', 'canceled')", name="status"
        ),
        sa.CheckConstraint("trigger IN ('manual', 'push')", name="trigger"),
    )
    op.create_index("ix_builds_project_id_id", "builds", ["project_id", "id"])
    op.create_index("ix_builds_org_id_status", "builds", ["org_id", "status"])
    op.execute("ALTER TABLE builds ENABLE ROW LEVEL SECURITY")
    op.execute("ALTER TABLE builds FORCE ROW LEVEL SECURITY")
    op.execute(
        f"CREATE POLICY tenant_isolation ON builds USING (org_id = {CURRENT_ORG}) WITH CHECK (org_id = {CURRENT_ORG})"
    )
    app_role = Settings().database_app_role
    if app_role:
        op.execute(f'GRANT SELECT, INSERT, UPDATE, DELETE ON builds TO "{app_role}"')


def downgrade() -> None:
    op.drop_table("builds")
