"""Add the platform AI provider switch and the storage cleanup outbox (Super Admin E2b).

Revision ID: p0e1f2a3b4c6
Revises: o9d0e1f2a3b5
Create Date: 2026-12-03 17:00:00.000000
"""
from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "p0e1f2a3b4c6"
down_revision: str | None = "o9d0e1f2a3b5"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_TABLES = ("platform_ai_control", "storage_cleanup_jobs")


def upgrade() -> None:
    op.create_table(
        "platform_ai_control",
        sa.Column("singleton_key", sa.Boolean(), server_default=sa.true(), nullable=False),
        sa.Column("mode", sa.String(length=20), server_default="default", nullable=False),
        sa.Column("reason", sa.String(length=500), nullable=True),
        sa.Column("updated_by", sa.Uuid(), nullable=True),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.CheckConstraint(
            "singleton_key IS TRUE", name=op.f("ck_platform_ai_control_singleton_key_true")
        ),
        sa.CheckConstraint(
            "mode IN ('default','groq_first','gemini_first','groq_only','gemini_only','all_off')",
            name=op.f("ck_platform_ai_control_mode"),
        ),
        sa.ForeignKeyConstraint(
            ["updated_by"],
            ["platform_admins.id"],
            name=op.f("fk_platform_ai_control_updated_by_platform_admins"),
            ondelete="SET NULL",
        ),
        sa.PrimaryKeyConstraint("singleton_key", name=op.f("pk_platform_ai_control")),
    )
    # The row must exist: AI steps fail closed when they cannot read it.
    op.execute("INSERT INTO platform_ai_control DEFAULT VALUES")

    # No FK and no `tenant_id` column: a job outlives the purged tenant, and the purge deletes
    # from every table that has a tenant_id.
    op.create_table(
        "storage_cleanup_jobs",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("former_tenant_id", sa.Uuid(), nullable=False),
        sa.Column("path", sa.Text(), nullable=False),
        sa.Column("status", sa.String(length=20), server_default="pending", nullable=False),
        sa.Column("attempts", sa.Integer(), server_default="0", nullable=False),
        sa.Column("next_attempt_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("last_error", sa.String(length=40), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.CheckConstraint("status IN ('pending','dead')", name=op.f("ck_storage_cleanup_jobs_status")),
        sa.CheckConstraint(
            "starts_with(path, former_tenant_id::text || '/')",
            name=op.f("ck_storage_cleanup_jobs_path_in_tenant"),
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_storage_cleanup_jobs")),
        sa.UniqueConstraint("path", name=op.f("uq_storage_cleanup_jobs_path")),
    )
    op.create_index(
        "ix_storage_cleanup_jobs_due", "storage_cleanup_jobs", ["status", "next_attempt_at"], unique=False
    )

    for table in _TABLES:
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
    # The executor only needs the mode, never who changed it or why.
    op.execute("GRANT SELECT (mode) ON platform_ai_control TO opsmind_app")
    op.execute(
        "CREATE POLICY read_mode ON platform_ai_control FOR SELECT TO opsmind_app USING (true)"
    )


def downgrade() -> None:
    op.execute(
        """
        DO $$
        BEGIN
            IF EXISTS (SELECT 1 FROM storage_cleanup_jobs) THEN
                RAISE EXCEPTION 'storage_cleanup_jobs is not empty; its file paths would be lost';
            END IF;
        END $$;
        """
    )
    op.drop_index("ix_storage_cleanup_jobs_due", table_name="storage_cleanup_jobs")
    op.drop_table("storage_cleanup_jobs")
    op.drop_table("platform_ai_control")
