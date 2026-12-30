"""PostgreSQL stacks (RDS) per environment.

Revision ID: 0009
Revises: 0008
Create Date: 2027-05-01
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0009"
down_revision: str | None = "0008"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.drop_constraint("kind", "infra_stacks", type_="check")
    op.drop_constraint("service_fields", "infra_stacks", type_="check")
    op.create_check_constraint("kind", "infra_stacks", "kind IN ('network', 'service', 'postgres')")
    op.create_check_constraint(
        "service_fields",
        "infra_stacks",
        "(kind = 'network') = (environment_id IS NULL) "
        "AND (kind = 'service') = (listener_port IS NOT NULL)",
    )
    op.create_index(
        "uq_infra_stacks_postgres_env",
        "infra_stacks",
        ["environment_id"],
        unique=True,
        postgresql_where=sa.text("kind = 'postgres'"),
    )


def downgrade() -> None:
    op.execute("DELETE FROM infra_stacks WHERE kind = 'postgres'")
    op.drop_index("uq_infra_stacks_postgres_env", "infra_stacks")
    op.drop_constraint("service_fields", "infra_stacks", type_="check")
    op.drop_constraint("kind", "infra_stacks", type_="check")
    op.create_check_constraint("kind", "infra_stacks", "kind IN ('network', 'service')")
    op.create_check_constraint(
        "service_fields",
        "infra_stacks",
        "(kind = 'service') = (environment_id IS NOT NULL AND listener_port IS NOT NULL)",
    )
