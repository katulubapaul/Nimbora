"""Service stacks (ECS on Fargate) next to networks.

Revision ID: 0008
Revises: 0007
Create Date: 2027-04-15
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0008"
down_revision: str | None = "0007"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column("infra_stacks", sa.Column("label", sa.String(100), nullable=True))
    op.execute("UPDATE infra_stacks SET label = region")
    op.alter_column("infra_stacks", "label", nullable=False)
    op.add_column(
        "infra_stacks",
        sa.Column(
            "environment_id",
            sa.Uuid(),
            sa.ForeignKey("environments.id", ondelete="RESTRICT"),
            nullable=True,
        ),
    )
    op.add_column("infra_stacks", sa.Column("listener_port", sa.Integer(), nullable=True))
    op.drop_constraint("uq_infra_stacks_connection_id_kind_region", "infra_stacks", type_="unique")
    op.drop_constraint("kind", "infra_stacks", type_="check")
    op.create_check_constraint("kind", "infra_stacks", "kind IN ('network', 'service')")
    op.create_check_constraint(
        "service_fields",
        "infra_stacks",
        "(kind = 'service') = (environment_id IS NOT NULL AND listener_port IS NOT NULL)",
    )
    op.create_index(
        "uq_infra_stacks_network", "infra_stacks", ["connection_id", "region"], unique=True,
        postgresql_where=sa.text("kind = 'network'"),
    )  # fmt: skip
    op.create_index(
        "uq_infra_stacks_service_env", "infra_stacks", ["environment_id"], unique=True,
        postgresql_where=sa.text("kind = 'service'"),
    )  # fmt: skip
    op.create_index(
        "uq_infra_stacks_service_port", "infra_stacks", ["connection_id", "region", "listener_port"],
        unique=True, postgresql_where=sa.text("kind = 'service'"),
    )  # fmt: skip


def downgrade() -> None:
    op.execute("DELETE FROM infra_stacks WHERE kind = 'service'")
    op.drop_index("uq_infra_stacks_service_port", "infra_stacks")
    op.drop_index("uq_infra_stacks_service_env", "infra_stacks")
    op.drop_index("uq_infra_stacks_network", "infra_stacks")
    op.drop_constraint("service_fields", "infra_stacks", type_="check")
    op.drop_constraint("kind", "infra_stacks", type_="check")
    op.create_check_constraint("kind", "infra_stacks", "kind IN ('network')")
    op.create_unique_constraint(
        "uq_infra_stacks_connection_id_kind_region",
        "infra_stacks",
        ["connection_id", "kind", "region"],
    )
    op.drop_column("infra_stacks", "listener_port")
    op.drop_column("infra_stacks", "environment_id")
    op.drop_column("infra_stacks", "label")
