"""Alert rules, notification channels, alert events. RLS.

Revision ID: 0013
Revises: 0012
Create Date: 2027-07-01
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import JSONB

from nimbora.core.config import Settings

revision: str = "0013"
down_revision: str | None = "0012"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

CURRENT_ORG = "nullif(current_setting('nimbora.org_id', true), '')::uuid"
TABLES = ("notification_channels", "alert_rules", "alert_events")
METRICS = ("down", "cpu", "memory", "errors_5xx", "latency")


def _ts(name: str, *, nullable: bool = False) -> sa.Column:  # type: ignore[type-arg]
    if nullable:
        return sa.Column(name, sa.DateTime(timezone=True), nullable=True)
    return sa.Column(name, sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False)


def _env_fk() -> sa.Column:  # type: ignore[type-arg]
    return sa.Column(
        "environment_id",
        sa.Uuid(),
        sa.ForeignKey("environments.id", ondelete="CASCADE"),
        nullable=False,
    )


def _org_fk() -> sa.Column:  # type: ignore[type-arg]
    return sa.Column(
        "org_id", sa.Uuid(), sa.ForeignKey("organizations.id", ondelete="CASCADE"), nullable=False
    )


def upgrade() -> None:
    op.create_table(
        "notification_channels",
        sa.Column("id", sa.Uuid(), primary_key=True),
        _org_fk(),
        sa.Column("name", sa.String(100), nullable=False),
        sa.Column("kind", sa.String(10), nullable=False),
        sa.Column("recipients", JSONB(), nullable=False),
        sa.Column("webhook_host", sa.String(253), nullable=True),
        sa.Column("webhook_ciphertext", sa.LargeBinary(), nullable=True),
        sa.Column("secret_ciphertext", sa.LargeBinary(), nullable=True),
        sa.Column("enabled", sa.Boolean(), nullable=False),
        _ts("last_sent_at", nullable=True),
        sa.Column("last_error", sa.String(500), nullable=True),
        sa.Column(
            "created_by_user_id",
            sa.Uuid(),
            sa.ForeignKey("users.id", ondelete="SET NULL"),
            nullable=True,
        ),
        _ts("created_at"),
        _ts("updated_at"),
        sa.UniqueConstraint("org_id", "name"),
        sa.CheckConstraint("kind IN ('email', 'webhook')", name="kind"),
        sa.CheckConstraint(
            "(kind = 'webhook') = (webhook_ciphertext IS NOT NULL AND secret_ciphertext IS NOT NULL)",
            name="webhook_fields",
        ),
    )
    op.create_table(
        "alert_rules",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("org_id", sa.Uuid(), nullable=False),
        sa.Column("project_id", sa.Uuid(), nullable=False),
        _env_fk(),
        sa.Column("name", sa.String(100), nullable=False),
        sa.Column("metric", sa.String(20), nullable=False),
        sa.Column("threshold", sa.Float(), nullable=False),
        sa.Column("duration_minutes", sa.Integer(), nullable=False),
        sa.Column("channel_ids", JSONB(), nullable=False),
        sa.Column("enabled", sa.Boolean(), nullable=False),
        sa.Column("state", sa.String(10), nullable=False),
        _ts("breach_since", nullable=True),
        sa.Column("last_value", sa.Float(), nullable=True),
        _ts("last_checked_at", nullable=True),
        sa.Column("last_error", sa.String(500), nullable=True),
        _ts("created_at"),
        _ts("updated_at"),
        sa.CheckConstraint(
            "metric IN (" + ", ".join(f"'{m}'" for m in METRICS) + ")", name="metric"
        ),
        sa.CheckConstraint("state IN ('ok', 'firing')", name="state"),
        sa.CheckConstraint("duration_minutes BETWEEN 1 AND 60", name="duration"),
        sa.ForeignKeyConstraint(
            ["project_id", "org_id"],
            ["projects.id", "projects.org_id"],
            ondelete="CASCADE",
            name="fk_alert_rules_project_id_org_id_projects",
        ),
    )
    op.create_index(
        "ix_alert_rules_org_id_environment_id", "alert_rules", ["org_id", "environment_id"]
    )
    op.create_table(
        "alert_events",
        sa.Column("id", sa.Uuid(), primary_key=True),
        _org_fk(),
        _env_fk(),
        sa.Column(
            "rule_id",
            sa.Uuid(),
            sa.ForeignKey("alert_rules.id", ondelete="SET NULL"),
            nullable=True,
        ),
        sa.Column("rule_name", sa.String(100), nullable=False),
        sa.Column("state", sa.String(10), nullable=False),
        sa.Column("value", sa.Float(), nullable=True),
        sa.Column("message", sa.String(500), nullable=False),
        sa.Column("deliveries", JSONB(), server_default="[]", nullable=False),
        _ts("created_at"),
        sa.CheckConstraint("state IN ('firing', 'resolved')", name="state"),
    )
    op.create_index(
        "ix_alert_events_org_id_environment_id_created_at",
        "alert_events",
        ["org_id", "environment_id", "created_at"],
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
