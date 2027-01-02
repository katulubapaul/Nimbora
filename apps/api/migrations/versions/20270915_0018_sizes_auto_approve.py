"""App sizes per environment; assistant auto-approval policy; new proposal kinds.

Revision ID: 0018
Revises: 0017
Create Date: 2027-09-15
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0018"
down_revision: str | None = "0017"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

OLD_KINDS = "kind IN ('set_variable', 'delete_variable', 'rollback', 'database_size')"
NEW_KINDS = (
    "kind IN ('set_variable', 'delete_variable', 'rollback', 'database_size', "
    "'create_alert_rule', 'app_size')"
)


def upgrade() -> None:
    op.add_column(
        "environments",
        sa.Column("app_size", sa.String(10), server_default="small", nullable=False),
    )
    op.add_column(
        "environments", sa.Column("app_tasks", sa.Integer(), server_default="1", nullable=False)
    )
    op.create_check_constraint(
        "app_size", "environments", "app_size IN ('small', 'medium', 'large', 'xlarge')"
    )
    op.create_check_constraint("app_tasks", "environments", "app_tasks BETWEEN 1 AND 4")
    op.add_column(
        "organizations",
        sa.Column(
            "ai_auto_approve", postgresql.JSONB(), server_default=sa.text("'[]'"), nullable=False
        ),
    )
    op.add_column(
        "ai_proposals",
        sa.Column("auto_approved", sa.Boolean(), server_default=sa.false(), nullable=False),
    )
    op.drop_constraint("kind", "ai_proposals", type_="check")
    op.create_check_constraint("kind", "ai_proposals", NEW_KINDS)


def downgrade() -> None:
    op.execute("DELETE FROM ai_proposals WHERE kind IN ('create_alert_rule', 'app_size')")
    op.drop_constraint("kind", "ai_proposals", type_="check")
    op.create_check_constraint("kind", "ai_proposals", OLD_KINDS)
    op.drop_column("ai_proposals", "auto_approved")
    op.drop_column("organizations", "ai_auto_approve")
    op.drop_constraint("app_tasks", "environments", type_="check")
    op.drop_constraint("app_size", "environments", type_="check")
    op.drop_column("environments", "app_tasks")
    op.drop_column("environments", "app_size")
