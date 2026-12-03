"""Add platform alerts and heartbeats (Super Admin E3a).

Revision ID: q1f2a3b4c5d7
Revises: p0e1f2a3b4c6
Create Date: 2026-12-03 19:00:00.000000
"""
from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "q1f2a3b4c5d7"
down_revision: str | None = "p0e1f2a3b4c6"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "platform_heartbeats",
        sa.Column("name", sa.String(length=40), nullable=False),
        sa.Column("beat_at", sa.DateTime(timezone=True), nullable=False),
        sa.PrimaryKeyConstraint("name", name=op.f("pk_platform_heartbeats")),
    )
    op.create_table(
        "platform_alerts",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("kind", sa.String(length=40), nullable=False),
        sa.Column("dedupe_key", sa.String(length=100), nullable=False),
        sa.Column("severity", sa.String(length=20), nullable=False),
        sa.Column("status", sa.String(length=20), server_default="open", nullable=False),
        sa.Column("subject_tenant_id", sa.Uuid(), nullable=True),
        sa.Column(
            "details",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default=sa.text("'{}'::jsonb"),
            nullable=False,
        ),
        sa.Column("first_seen_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("last_seen_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("resolved_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("acknowledged_by", sa.Uuid(), nullable=True),
        sa.Column("acknowledged_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("notified_at", sa.DateTime(timezone=True), nullable=True),
        sa.CheckConstraint(
            "severity IN ('critical','warning')", name=op.f("ck_platform_alerts_severity")
        ),
        sa.CheckConstraint(
            "status IN ('open','acknowledged','resolved')", name=op.f("ck_platform_alerts_status")
        ),
        sa.ForeignKeyConstraint(
            ["acknowledged_by"],
            ["platform_admins.id"],
            name=op.f("fk_platform_alerts_acknowledged_by_platform_admins"),
            ondelete="SET NULL",
        ),
        # A company's alerts go with it when it is permanently deleted.
        sa.ForeignKeyConstraint(
            ["subject_tenant_id"],
            ["tenants.id"],
            name=op.f("fk_platform_alerts_subject_tenant_id_tenants"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_platform_alerts")),
    )
    op.create_index(
        "uq_platform_alerts_active",
        "platform_alerts",
        ["dedupe_key"],
        unique=True,
        postgresql_where=sa.text("status <> 'resolved'"),
    )
    op.create_index(
        "ix_platform_alerts_status_first_seen_at", "platform_alerts", ["status", "first_seen_at"]
    )
    op.create_index(
        op.f("ix_platform_alerts_subject_tenant_id"), "platform_alerts", ["subject_tenant_id"]
    )
    # The monitor scans all companies every minute.
    op.create_index(
        "ix_runs_in_progress",
        "runs",
        ["status", "updated_at"],
        postgresql_where=sa.text("status IN ('queued', 'running', 'retrying')"),
    )
    op.create_index("ix_runs_finished_at", "runs", ["finished_at"])

    for table in ("platform_heartbeats", "platform_alerts"):
        op.execute(f"ALTER TABLE {table} ENABLE ROW LEVEL SECURITY")
        op.execute(
            f"""
            REVOKE ALL ON TABLE {table} FROM PUBLIC;
            DO $$
            DECLARE r TEXT;
            BEGIN
                FOREACH r IN ARRAY ARRAY['opsmind_app', 'anon', 'authenticated'] LOOP
                    IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = r) THEN
                        EXECUTE format('REVOKE ALL ON TABLE {table} FROM %I', r);
                    END IF;
                END LOOP;
            END $$;
            """
        )


def downgrade() -> None:
    op.drop_index("ix_runs_finished_at", table_name="runs")
    op.drop_index("ix_runs_in_progress", table_name="runs")
    op.drop_table("platform_alerts")
    op.drop_table("platform_heartbeats")
