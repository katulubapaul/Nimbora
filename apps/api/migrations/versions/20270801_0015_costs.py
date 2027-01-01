"""Daily AWS costs per stack and the refresh state per connection. RLS.

Revision ID: 0015
Revises: 0014
Create Date: 2027-08-01
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

from nimbora.core.config import Settings

revision: str = "0015"
down_revision: str | None = "0014"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

CURRENT_ORG = "nullif(current_setting('nimbora.org_id', true), '')::uuid"
TABLES = ("cost_entries", "cost_syncs")
OLD_METRICS = ("down", "cpu", "memory", "errors_5xx", "latency")
METRICS = (*OLD_METRICS, "cost", "vulnerabilities")


def _metric_check(metrics: tuple[str, ...]) -> None:
    op.drop_constraint("metric", "alert_rules", type_="check")
    op.create_check_constraint(
        "metric", "alert_rules", "metric IN (" + ", ".join(f"'{m}'" for m in metrics) + ")"
    )


def _fk(
    name: str, table: str, ondelete: str, *, nullable: bool = False, pk: bool = False
) -> sa.Column:  # type: ignore[type-arg]
    return sa.Column(
        name, sa.Uuid(), sa.ForeignKey(f"{table}.id", ondelete=ondelete), nullable=nullable,
        primary_key=pk,
    )  # fmt: skip


def upgrade() -> None:
    _metric_check(METRICS)
    op.create_table(
        "cost_entries",
        sa.Column("id", sa.BigInteger(), primary_key=True, autoincrement=True),
        _fk("org_id", "organizations", "CASCADE"),
        _fk("connection_id", "cloud_connections", "CASCADE"),
        sa.Column("day", sa.Date(), nullable=False),
        sa.Column("stack_key", sa.String(40), nullable=False),
        sa.Column("stack_kind", sa.String(20), nullable=True),
        _fk("environment_id", "environments", "SET NULL", nullable=True),
        sa.Column("amount", sa.Float(), nullable=False),
        sa.Column("currency", sa.String(3), nullable=False),
        sa.Column("estimated", sa.Boolean(), nullable=False),
        sa.UniqueConstraint("connection_id", "day", "stack_key"),
    )
    op.create_index(
        "ix_cost_entries_org_id_environment_id_day",
        "cost_entries",
        ["org_id", "environment_id", "day"],
    )
    op.create_table(
        "cost_syncs",
        _fk("connection_id", "cloud_connections", "CASCADE", pk=True),
        _fk("org_id", "organizations", "CASCADE"),
        sa.Column("status", sa.String(20), nullable=False),
        sa.Column("refreshed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("tag_status", sa.String(20), nullable=False),
        sa.Column("error", sa.String(500), nullable=True),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
        sa.Column(
            "updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
    )
    for table in TABLES:
        op.execute(f"ALTER TABLE {table} ENABLE ROW LEVEL SECURITY")
        op.execute(f"ALTER TABLE {table} FORCE ROW LEVEL SECURITY")
        op.execute(
            f"CREATE POLICY tenant_isolation ON {table} "
            f"USING (org_id = {CURRENT_ORG}) WITH CHECK (org_id = {CURRENT_ORG})"
        )
    app_role = Settings().database_app_role
    if app_role:
        for table in TABLES:
            op.execute(f'GRANT SELECT, INSERT, UPDATE, DELETE ON {table} TO "{app_role}"')
        op.execute(f'GRANT USAGE ON SEQUENCE cost_entries_id_seq TO "{app_role}"')


def downgrade() -> None:
    op.execute("DELETE FROM alert_rules WHERE metric IN ('cost', 'vulnerabilities')")
    _metric_check(OLD_METRICS)
    for table in reversed(TABLES):
        op.drop_table(table)
