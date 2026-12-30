"""Cloud connections (AWS roles assumed with an external ID). RLS.

Revision ID: 0006
Revises: 0005
Create Date: 2027-03-15
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

from nimbora.core.config import Settings

revision: str = "0006"
down_revision: str | None = "0005"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

CURRENT_ORG = "nullif(current_setting('nimbora.org_id', true), '')::uuid"


def upgrade() -> None:
    op.create_table(
        "cloud_connections",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column(
            "org_id",
            sa.Uuid(),
            sa.ForeignKey("organizations.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("name", sa.String(100), nullable=False),
        sa.Column("provider", sa.String(20), nullable=False),
        sa.Column("external_id", sa.String(64), nullable=False, unique=True),
        sa.Column("default_region", sa.String(20), nullable=False),
        sa.Column("role_arn", sa.String(600), nullable=True),
        sa.Column("account_id", sa.String(12), nullable=True),
        sa.Column("status", sa.String(20), nullable=False),
        sa.Column("last_error", sa.String(2000), nullable=True),
        sa.Column("last_checked_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("verified_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("workflow_id", sa.String(100), nullable=True),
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
        sa.UniqueConstraint("org_id", "name"),
        sa.CheckConstraint("provider IN ('aws')", name="provider"),
        sa.CheckConstraint(
            "status IN ('pending', 'verifying', 'verified', 'failed')", name="status"
        ),
    )
    op.create_index("ix_cloud_connections_org_id_id", "cloud_connections", ["org_id", "id"])
    op.execute("ALTER TABLE cloud_connections ENABLE ROW LEVEL SECURITY")
    op.execute("ALTER TABLE cloud_connections FORCE ROW LEVEL SECURITY")
    op.execute(
        "CREATE POLICY tenant_isolation ON cloud_connections "
        f"USING (org_id = {CURRENT_ORG}) WITH CHECK (org_id = {CURRENT_ORG})"
    )
    app_role = Settings().database_app_role
    if app_role:
        op.execute(f'GRANT SELECT, INSERT, UPDATE, DELETE ON cloud_connections TO "{app_role}"')


def downgrade() -> None:
    op.drop_table("cloud_connections")
