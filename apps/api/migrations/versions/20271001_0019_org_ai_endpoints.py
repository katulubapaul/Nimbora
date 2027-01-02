"""Organizations' own OpenAI-compatible endpoints (sealed URL and key). RLS.

Revision ID: 0019
Revises: 0018
Create Date: 2027-10-01
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

from nimbora.core.config import Settings

revision: str = "0019"
down_revision: str | None = "0018"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

CURRENT_ORG = "nullif(current_setting('nimbora.org_id', true), '')::uuid"


def upgrade() -> None:
    op.create_table(
        "org_ai_endpoints",
        sa.Column(
            "org_id",
            sa.Uuid(),
            sa.ForeignKey("organizations.id", ondelete="CASCADE"),
            primary_key=True,
        ),
        sa.Column("host", sa.String(255), nullable=False),
        sa.Column("model", sa.String(200), nullable=False),
        sa.Column("url_ciphertext", sa.LargeBinary(), nullable=False),
        sa.Column("key_ciphertext", sa.LargeBinary(), nullable=True),
        sa.Column(
            "updated_by_user_id",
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
    )
    op.execute("ALTER TABLE org_ai_endpoints ENABLE ROW LEVEL SECURITY")
    op.execute("ALTER TABLE org_ai_endpoints FORCE ROW LEVEL SECURITY")
    op.execute(
        "CREATE POLICY tenant_isolation ON org_ai_endpoints "
        f"USING (org_id = {CURRENT_ORG}) WITH CHECK (org_id = {CURRENT_ORG})"
    )
    app_role = Settings().database_app_role
    if app_role:
        op.execute(f'GRANT SELECT, INSERT, UPDATE, DELETE ON org_ai_endpoints TO "{app_role}"')


def downgrade() -> None:
    op.drop_table("org_ai_endpoints")
