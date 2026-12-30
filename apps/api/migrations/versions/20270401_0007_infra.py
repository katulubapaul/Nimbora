"""Infrastructure stacks and OpenTofu plans (RLS); role template version on connections.

Revision ID: 0007
Revises: 0006
Create Date: 2027-04-01
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

from nimbora.core.config import Settings

revision: str = "0007"
down_revision: str | None = "0006"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

CURRENT_ORG = "nullif(current_setting('nimbora.org_id', true), '')::uuid"
TABLES = ("infra_stacks", "infra_plans")


def _ts(*, updated: bool) -> list[sa.Column[object]]:
    cols: list[sa.Column[object]] = [
        sa.Column(
            "created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        )
    ]
    if updated:
        cols.append(
            sa.Column(
                "updated_at",
                sa.DateTime(timezone=True),
                server_default=sa.func.now(),
                nullable=False,
            )
        )
    return cols


def upgrade() -> None:
    op.add_column("cloud_connections", sa.Column("template_version", sa.String(20), nullable=True))
    # Connections verified before 4b used the 4a template (no state bucket).
    op.execute("UPDATE cloud_connections SET template_version = '4a-1' WHERE status = 'verified'")

    op.create_table(
        "infra_stacks",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column(
            "org_id",
            sa.Uuid(),
            sa.ForeignKey("organizations.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column(
            "connection_id",
            sa.Uuid(),
            sa.ForeignKey("cloud_connections.id", ondelete="RESTRICT"),
            nullable=False,
        ),
        sa.Column("kind", sa.String(20), nullable=False),
        sa.Column("region", sa.String(20), nullable=False),
        sa.Column("status", sa.String(20), nullable=False),
        sa.Column("spec", postgresql.JSONB(), nullable=False),
        sa.Column("outputs", postgresql.JSONB(), nullable=False),
        sa.Column("state_key", sa.String(200), nullable=False),
        sa.Column("last_applied_at", sa.DateTime(timezone=True), nullable=True),
        *_ts(updated=True),
        sa.UniqueConstraint("connection_id", "kind", "region"),
        sa.CheckConstraint("kind IN ('network')", name="kind"),
        sa.CheckConstraint("status IN ('empty', 'ready', 'failed', 'destroyed')", name="status"),
    )
    op.create_index("ix_infra_stacks_org_id_id", "infra_stacks", ["org_id", "id"])

    op.create_table(
        "infra_plans",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column(
            "org_id",
            sa.Uuid(),
            sa.ForeignKey("organizations.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column(
            "stack_id",
            sa.Uuid(),
            sa.ForeignKey("infra_stacks.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("operation", sa.String(20), nullable=False),
        sa.Column("status", sa.String(20), nullable=False),
        sa.Column("spec", postgresql.JSONB(), nullable=False),
        sa.Column("summary", postgresql.JSONB(), nullable=True),
        sa.Column("plan_sha256", sa.String(64), nullable=True),
        sa.Column("log_bytes", sa.Integer(), nullable=False),
        sa.Column("error", sa.String(2000), nullable=True),
        sa.Column("workflow_id", sa.String(100), nullable=True),
        sa.Column(
            "requested_by_user_id",
            sa.Uuid(),
            sa.ForeignKey("users.id", ondelete="SET NULL"),
            nullable=True,
        ),
        sa.Column(
            "decided_by_user_id",
            sa.Uuid(),
            sa.ForeignKey("users.id", ondelete="SET NULL"),
            nullable=True,
        ),
        sa.Column("self_approved", sa.Boolean(), server_default=sa.false(), nullable=False),
        sa.Column("decided_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("started_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("apply_started_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("finished_at", sa.DateTime(timezone=True), nullable=True),
        *_ts(updated=False),
        sa.CheckConstraint("operation IN ('apply', 'destroy')", name="operation"),
        sa.CheckConstraint(
            "status IN ('planning', 'no_changes', 'awaiting_approval', 'applying', 'applied', "
            "'failed', 'rejected', 'discarded', 'expired')",
            name="status",
        ),
    )
    op.create_index("ix_infra_plans_stack_id_id", "infra_plans", ["stack_id", "id"])
    op.create_index(
        "uq_infra_plans_open_per_stack",
        "infra_plans",
        ["stack_id"],
        unique=True,
        postgresql_where=sa.text("status IN ('planning', 'awaiting_approval', 'applying')"),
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


def downgrade() -> None:
    for table in reversed(TABLES):
        op.drop_table(table)
    op.drop_column("cloud_connections", "template_version")
