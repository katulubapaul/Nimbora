"""External sign-in identities (GitHub), linked to users.

Revision ID: 0005
Revises: 0004
Create Date: 2027-03-01
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

from nimbora.core.config import Settings

revision: str = "0005"
down_revision: str | None = "0004"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    # Not tenant-scoped (like users), so no row-level security.
    op.create_table(
        "user_identities",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column(
            "user_id", sa.Uuid(), sa.ForeignKey("users.id", ondelete="CASCADE"), nullable=False
        ),
        sa.Column("provider", sa.String(40), nullable=False),
        sa.Column("subject", sa.String(255), nullable=False),
        sa.Column("login", sa.String(100), nullable=False),
        sa.Column("last_login_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
        sa.UniqueConstraint("provider", "subject"),
        sa.UniqueConstraint("user_id", "provider"),
        sa.CheckConstraint("provider IN ('github')", name="provider"),
    )
    op.create_index("ix_user_identities_user_id", "user_identities", ["user_id"])
    app_role = Settings().database_app_role
    if app_role:
        op.execute(f'GRANT SELECT, INSERT, UPDATE, DELETE ON user_identities TO "{app_role}"')


def downgrade() -> None:
    op.drop_table("user_identities")
