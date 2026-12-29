"""Releases, deployments, environment runtime state (RLS, app-role grants).

Revision ID: 0004
Revises: 0003
Create Date: 2027-02-15
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

from nimbora.core.config import Settings

revision: str = "0004"
down_revision: str | None = "0003"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

CURRENT_ORG = "nullif(current_setting('nimbora.org_id', true), '')::uuid"
TABLES = ("releases", "deployments", "environment_runtime")


def _ts(updated: bool = True) -> list[sa.Column[object]]:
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


def _project_fk(table: str) -> sa.ForeignKeyConstraint:
    return sa.ForeignKeyConstraint(
        ["project_id", "org_id"],
        ["projects.id", "projects.org_id"],
        ondelete="CASCADE",
        name=f"fk_{table}_project_id_org_id_projects",
    )


def upgrade() -> None:
    op.create_table(
        "releases",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("org_id", sa.Uuid(), nullable=False),
        sa.Column("project_id", sa.Uuid(), nullable=False),
        sa.Column(
            "environment_id",
            sa.Uuid(),
            sa.ForeignKey("environments.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("version", sa.Integer(), nullable=False),
        sa.Column(
            "build_id", sa.Uuid(), sa.ForeignKey("builds.id", ondelete="SET NULL"), nullable=True
        ),
        sa.Column("image_ref", sa.String(300), nullable=False),
        sa.Column("image_digest", sa.String(71), nullable=False),
        sa.Column("port", sa.Integer(), nullable=False),
        sa.Column("commit_sha", sa.String(40), nullable=True),
        sa.Column(
            "created_by_user_id",
            sa.Uuid(),
            sa.ForeignKey("users.id", ondelete="SET NULL"),
            nullable=True,
        ),
        *_ts(updated=False),
        _project_fk("releases"),
        sa.UniqueConstraint("environment_id", "version"),
    )
    op.create_index("ix_releases_environment_id_id", "releases", ["environment_id", "id"])
    op.create_table(
        "deployments",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("org_id", sa.Uuid(), nullable=False),
        sa.Column("project_id", sa.Uuid(), nullable=False),
        sa.Column(
            "environment_id",
            sa.Uuid(),
            sa.ForeignKey("environments.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column(
            "release_id",
            sa.Uuid(),
            sa.ForeignKey("releases.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("kind", sa.String(20), nullable=False),
        sa.Column("status", sa.String(20), nullable=False),
        sa.Column("workflow_id", sa.String(100), nullable=True),
        sa.Column("container", sa.String(120), nullable=True),
        sa.Column("error", sa.String(2000), nullable=True),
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
        sa.Column("decided_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("started_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("finished_at", sa.DateTime(timezone=True), nullable=True),
        *_ts(),
        _project_fk("deployments"),
        sa.CheckConstraint(
            "status IN ('pending_approval', 'queued', 'running', 'succeeded', 'failed', 'rejected', 'canceled')",
            name="status",
        ),
        sa.CheckConstraint("kind IN ('deploy', 'rollback')", name="kind"),
    )
    op.create_index("ix_deployments_environment_id_id", "deployments", ["environment_id", "id"])
    op.create_table(
        "environment_runtime",
        sa.Column(
            "environment_id",
            sa.Uuid(),
            sa.ForeignKey("environments.id", ondelete="CASCADE"),
            primary_key=True,
        ),
        sa.Column("org_id", sa.Uuid(), nullable=False),
        sa.Column(
            "live_release_id",
            sa.Uuid(),
            sa.ForeignKey("releases.id", ondelete="SET NULL"),
            nullable=True,
        ),
        sa.Column(
            "live_deployment_id",
            sa.Uuid(),
            sa.ForeignKey("deployments.id", ondelete="SET NULL"),
            nullable=True,
        ),
        sa.Column("container", sa.String(120), nullable=True),
        sa.Column("url", sa.String(300), nullable=True),
        *_ts(),
    )
    for table in TABLES:
        op.execute(f"ALTER TABLE {table} ENABLE ROW LEVEL SECURITY")
        op.execute(f"ALTER TABLE {table} FORCE ROW LEVEL SECURITY")
        op.execute(
            f"CREATE POLICY tenant_isolation ON {table} USING (org_id = {CURRENT_ORG}) WITH CHECK (org_id = {CURRENT_ORG})"
        )
    app_role = Settings().database_app_role
    if app_role:
        for table in TABLES:
            op.execute(f'GRANT SELECT, INSERT, UPDATE, DELETE ON {table} TO "{app_role}"')


def downgrade() -> None:
    for table in reversed(TABLES):
        op.drop_table(table)
