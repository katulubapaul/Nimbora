"""Sources and detection: GitHub installations, webhook deliveries, project sources, source
snapshots, app detections. RLS on tenant tables; grants for the application role.

Revision ID: 0002
Revises: 0001
Create Date: 2027-01-15
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

from nimbora.core.config import Settings

revision: str = "0002"
down_revision: str | None = "0001"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

RLS_TABLES = ("project_sources", "source_snapshots", "app_detections")
TABLES = ("github_installations", "webhook_deliveries", *RLS_TABLES)
CURRENT_ORG = "nullif(current_setting('nimbora.org_id', true), '')::uuid"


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
        "github_installations",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column(
            "org_id",
            sa.Uuid(),
            sa.ForeignKey("organizations.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("installation_id", sa.BigInteger(), nullable=False),
        sa.Column("account_login", sa.String(100), nullable=False),
        sa.Column("account_type", sa.String(20), nullable=False),
        sa.Column("status", sa.String(20), nullable=False),
        sa.Column(
            "linked_by_user_id",
            sa.Uuid(),
            sa.ForeignKey("users.id", ondelete="SET NULL"),
            nullable=True,
        ),
        *_ts(),
        sa.CheckConstraint("status IN ('active', 'suspended', 'deleted')", name="status"),
        sa.UniqueConstraint("installation_id"),
    )
    op.create_index("ix_github_installations_org_id", "github_installations", ["org_id"])

    op.create_table(
        "webhook_deliveries",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("provider", sa.String(20), nullable=False),
        sa.Column("delivery_id", sa.String(100), nullable=False),
        sa.Column("event", sa.String(50), nullable=False),
        sa.Column("action", sa.String(50), nullable=True),
        sa.Column("installation_id", sa.BigInteger(), nullable=True),
        sa.Column("status", sa.String(20), nullable=False),
        sa.Column("received_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("processed_at", sa.DateTime(timezone=True), nullable=True),
        sa.UniqueConstraint("delivery_id"),
    )

    op.create_table(
        "project_sources",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("org_id", sa.Uuid(), nullable=False),
        sa.Column("project_id", sa.Uuid(), nullable=False),
        sa.Column("kind", sa.String(20), nullable=False),
        sa.Column(
            "installation_ref",
            sa.Uuid(),
            sa.ForeignKey("github_installations.id", ondelete="SET NULL"),
            nullable=True,
        ),
        sa.Column("repository_id", sa.BigInteger(), nullable=True),
        sa.Column("repository_full_name", sa.String(200), nullable=True),
        sa.Column("branch", sa.String(255), nullable=True),
        sa.Column("root_directory", sa.String(255), nullable=False),
        sa.Column("last_push_sha", sa.String(40), nullable=True),
        sa.Column("last_push_at", sa.DateTime(timezone=True), nullable=True),
        *_ts(),
        _project_fk("project_sources"),
        sa.CheckConstraint("kind IN ('github', 'upload')", name="kind"),
        sa.CheckConstraint(
            # installation_ref may be NULL: the installation was unlinked and the source is
            # disconnected until a new installation is chosen.
            "kind <> 'github' OR (repository_id IS NOT NULL "
            "AND repository_full_name IS NOT NULL AND branch IS NOT NULL)",
            name="github_fields",
        ),
        sa.UniqueConstraint("project_id"),
    )
    op.create_index("ix_project_sources_repository_id", "project_sources", ["repository_id"])

    op.create_table(
        "source_snapshots",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("org_id", sa.Uuid(), nullable=False),
        sa.Column("project_id", sa.Uuid(), nullable=False),
        sa.Column("kind", sa.String(20), nullable=False),
        sa.Column("ref", sa.String(255), nullable=True),
        sa.Column("commit_sha", sa.String(40), nullable=True),
        sa.Column("artifact_key", sa.String(300), nullable=False),
        sa.Column("size_bytes", sa.BigInteger(), nullable=False),
        sa.Column("sha256", sa.String(64), nullable=False),
        sa.Column("original_filename", sa.String(255), nullable=True),
        sa.Column(
            "created_by_user_id",
            sa.Uuid(),
            sa.ForeignKey("users.id", ondelete="SET NULL"),
            nullable=True,
        ),
        *_ts(updated=False),
        _project_fk("source_snapshots"),
        sa.CheckConstraint("kind IN ('github', 'upload')", name="kind"),
    )
    op.create_index("ix_source_snapshots_project_id_id", "source_snapshots", ["project_id", "id"])

    op.create_table(
        "app_detections",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("org_id", sa.Uuid(), nullable=False),
        sa.Column("project_id", sa.Uuid(), nullable=False),
        sa.Column(
            "snapshot_id",
            sa.Uuid(),
            sa.ForeignKey("source_snapshots.id", ondelete="SET NULL"),
            nullable=True,
        ),
        sa.Column("status", sa.String(20), nullable=False),
        sa.Column("requested_ref", sa.String(255), nullable=True),
        sa.Column("root_directory", sa.String(255), nullable=False),
        sa.Column("workflow_id", sa.String(100), nullable=True),
        sa.Column("detector_version", sa.String(20), nullable=True),
        sa.Column("result", postgresql.JSONB(), nullable=True),
        sa.Column("error", sa.String(500), nullable=True),
        sa.Column("confirmed_spec", postgresql.JSONB(), nullable=True),
        sa.Column(
            "confirmed_by_user_id",
            sa.Uuid(),
            sa.ForeignKey("users.id", ondelete="SET NULL"),
            nullable=True,
        ),
        sa.Column("confirmed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column(
            "created_by_user_id",
            sa.Uuid(),
            sa.ForeignKey("users.id", ondelete="SET NULL"),
            nullable=True,
        ),
        *_ts(),
        _project_fk("app_detections"),
        sa.CheckConstraint(
            "status IN ('pending', 'running', 'succeeded', 'failed')", name="status"
        ),
    )
    op.create_index("ix_app_detections_project_id_id", "app_detections", ["project_id", "id"])

    for table in RLS_TABLES:
        op.execute(f"ALTER TABLE {table} ENABLE ROW LEVEL SECURITY")
        op.execute(f"ALTER TABLE {table} FORCE ROW LEVEL SECURITY")
        op.execute(
            f"CREATE POLICY tenant_isolation ON {table} "
            f"USING (org_id = {CURRENT_ORG}) WITH CHECK (org_id = {CURRENT_ORG})"
        )

    app_role = Settings().database_app_role
    if app_role:
        # Validated against ^[a-z_][a-z0-9_]{0,62}$ by Settings.
        for table in TABLES:
            op.execute(f'GRANT SELECT, INSERT, UPDATE, DELETE ON {table} TO "{app_role}"')


def downgrade() -> None:
    for table in reversed(TABLES):
        op.drop_table(table)
