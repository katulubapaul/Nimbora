"""Static site stacks and drift results.

Revision ID: 0010
Revises: 0009
Create Date: 2027-05-15
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0010"
down_revision: str | None = "0009"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.drop_constraint("kind", "infra_stacks", type_="check")
    op.create_check_constraint(
        "kind", "infra_stacks", "kind IN ('network', 'service', 'postgres', 'site')"
    )
    op.create_index(
        "uq_infra_stacks_frontend_env",
        "infra_stacks",
        ["environment_id"],
        unique=True,
        postgresql_where=sa.text("kind IN ('service', 'site')"),
    )
    op.add_column(
        "infra_stacks",
        sa.Column("drift_status", sa.String(20), server_default="unknown", nullable=False),
    )
    op.add_column(
        "infra_stacks",
        sa.Column("drift", postgresql.JSONB(), server_default="[]", nullable=False),
    )
    op.add_column(
        "infra_stacks", sa.Column("drift_checked_at", sa.DateTime(timezone=True), nullable=True)
    )
    op.add_column("infra_stacks", sa.Column("drift_error", sa.String(500), nullable=True))
    op.create_check_constraint(
        "drift_status",
        "infra_stacks",
        "drift_status IN ('unknown', 'in_sync', 'drifted', 'error')",
    )


def downgrade() -> None:
    op.drop_constraint("drift_status", "infra_stacks", type_="check")
    for column in ("drift_error", "drift_checked_at", "drift", "drift_status"):
        op.drop_column("infra_stacks", column)
    op.drop_index("uq_infra_stacks_frontend_env", "infra_stacks")
    op.execute("DELETE FROM infra_stacks WHERE kind = 'site'")
    op.drop_constraint("kind", "infra_stacks", type_="check")
    op.create_check_constraint("kind", "infra_stacks", "kind IN ('network', 'service', 'postgres')")
