"""Image vulnerability scans; environments.block_critical. RLS.

Revision ID: 0014
Revises: 0013
Create Date: 2027-07-15
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import JSONB

from nimbora.core.config import Settings

revision: str = "0014"
down_revision: str | None = "0013"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

CURRENT_ORG = "nullif(current_setting('nimbora.org_id', true), '')::uuid"


def _int(name: str) -> sa.Column:  # type: ignore[type-arg]
    return sa.Column(name, sa.Integer(), nullable=False)


def upgrade() -> None:
    op.add_column(
        "environments",
        sa.Column("block_critical", sa.Boolean(), server_default=sa.false(), nullable=False),
    )
    op.create_table(
        "image_scans",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column(
            "org_id",
            sa.Uuid(),
            sa.ForeignKey("organizations.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("project_id", sa.Uuid(), nullable=False),
        sa.Column(
            "build_id", sa.Uuid(), sa.ForeignKey("builds.id", ondelete="CASCADE"), nullable=False
        ),
        sa.Column("image_digest", sa.String(71), nullable=False),
        sa.Column("trigger", sa.String(20), nullable=False),
        sa.Column("status", sa.String(20), nullable=False),
        *(_int(s) for s in ("critical", "high", "medium", "low", "unknown")),
        sa.Column("findings", JSONB(), server_default="[]", nullable=False),
        _int("findings_total"),
        sa.Column("scanner_version", sa.String(40), nullable=True),
        sa.Column("db_updated_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("error", sa.String(500), nullable=True),
        sa.Column("started_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("finished_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
        sa.CheckConstraint("status IN ('queued', 'running', 'succeeded', 'failed')", name="status"),
    )
    op.create_index(
        "ix_image_scans_org_id_build_id_created_at",
        "image_scans",
        ["org_id", "build_id", "created_at"],
    )
    op.create_index("ix_image_scans_org_id_image_digest", "image_scans", ["org_id", "image_digest"])
    op.execute("ALTER TABLE image_scans ENABLE ROW LEVEL SECURITY")
    op.execute("ALTER TABLE image_scans FORCE ROW LEVEL SECURITY")
    op.execute(
        "CREATE POLICY tenant_isolation ON image_scans "
        f"USING (org_id = {CURRENT_ORG}) WITH CHECK (org_id = {CURRENT_ORG})"
    )
    app_role = Settings().database_app_role
    if app_role:
        op.execute(f'GRANT SELECT, INSERT, UPDATE, DELETE ON image_scans TO "{app_role}"')


def downgrade() -> None:
    op.drop_table("image_scans")
    op.drop_column("environments", "block_critical")
