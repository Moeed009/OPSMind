"""Add run cancel requests and the platform-level workflow hold (Super Admin E2a).

Revision ID: o9d0e1f2a3b5
Revises: n8c9d0e1f2a4
Create Date: 2026-12-03 15:00:00.000000
"""
from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "o9d0e1f2a3b5"
down_revision: str | None = "n8c9d0e1f2a4"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column(
        "workflows", sa.Column("platform_paused_at", sa.DateTime(timezone=True), nullable=True)
    )
    # No FK to runs: a FK check would wait for the row lock an executing run holds.
    op.create_table(
        "run_cancel_requests",
        sa.Column("run_id", sa.Uuid(), nullable=False),
        sa.Column("tenant_id", sa.Uuid(), nullable=False),
        sa.Column("requested_by", sa.Uuid(), nullable=True),
        sa.Column("reason", sa.String(length=500), nullable=False),
        sa.Column(
            "requested_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.ForeignKeyConstraint(
            ["requested_by"],
            ["platform_admins.id"],
            name=op.f("fk_run_cancel_requests_requested_by_platform_admins"),
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["tenant_id"],
            ["tenants.id"],
            name=op.f("fk_run_cancel_requests_tenant_id_tenants"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("run_id", name=op.f("pk_run_cancel_requests")),
    )
    op.create_index(
        op.f("ix_run_cancel_requests_tenant_id"), "run_cancel_requests", ["tenant_id"], unique=False
    )
    op.execute("ALTER TABLE run_cancel_requests ENABLE ROW LEVEL SECURITY")
    op.execute("ALTER TABLE run_cancel_requests FORCE ROW LEVEL SECURITY")
    op.execute(
        "CREATE POLICY tenant_isolation ON run_cancel_requests "
        "USING (tenant_id = (SELECT app_tenant_id())) "
        "WITH CHECK (tenant_id = (SELECT app_tenant_id()))"
    )
    op.execute(
        """
        REVOKE ALL ON TABLE run_cancel_requests FROM PUBLIC;
        DO $$
        DECLARE r TEXT;
        BEGIN
            FOREACH r IN ARRAY ARRAY['opsmind_app', 'anon', 'authenticated'] LOOP
                IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = r) THEN
                    EXECUTE format('REVOKE ALL ON TABLE run_cancel_requests FROM %I', r);
                END IF;
            END LOOP;
        END $$;
        """
    )
    # Workers only need to know that a request exists, never who asked or why.
    op.execute("GRANT SELECT (run_id, tenant_id) ON run_cancel_requests TO opsmind_app")


def downgrade() -> None:
    op.execute("DROP POLICY IF EXISTS tenant_isolation ON run_cancel_requests")
    op.drop_index(op.f("ix_run_cancel_requests_tenant_id"), table_name="run_cancel_requests")
    op.drop_table("run_cancel_requests")
    op.drop_column("workflows", "platform_paused_at")
