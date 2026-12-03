"""Add platform_admin_sessions table for Super Admin session tracking and refresh-token rotation.

Revision ID: n8c9d0e1f2a4
Revises: m7b8c9d0e1f3
Create Date: 2026-12-03 13:00:00.000000
"""
from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "n8c9d0e1f2a4"
down_revision: str | None = "m7b8c9d0e1f3"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "platform_admin_sessions",
        sa.Column("sid", sa.Uuid(), nullable=False),
        sa.Column("admin_id", sa.Uuid(), nullable=False),
        sa.Column("current_jti_hash", sa.String(length=64), nullable=True),
        sa.Column("previous_jti_hash", sa.String(length=64), nullable=True),
        sa.Column("previous_rotated_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("ip_address", sa.String(length=64), nullable=True),
        sa.Column("user_agent", sa.String(length=256), nullable=True),
        sa.Column("mfa", sa.Boolean(), server_default=sa.false(), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column("last_seen_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("revoked_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("revoked_reason", sa.String(length=120), nullable=True),
        sa.ForeignKeyConstraint(
            ["admin_id"],
            ["platform_admins.id"],
            name=op.f("fk_platform_admin_sessions_admin_id_platform_admins"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("sid", name=op.f("pk_platform_admin_sessions")),
    )
    op.create_index(
        op.f("ix_platform_admin_sessions_admin_id"),
        "platform_admin_sessions",
        ["admin_id"],
        unique=False,
    )

    op.execute(
        """
        REVOKE ALL ON TABLE platform_admin_sessions FROM PUBLIC;
        DO $$
        DECLARE r TEXT;
        BEGIN
            FOREACH r IN ARRAY ARRAY['opsmind_app', 'anon', 'authenticated'] LOOP
                IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = r) THEN
                    EXECUTE format('REVOKE ALL ON TABLE platform_admin_sessions FROM %I', r);
                END IF;
            END LOOP;
        END $$;
        """
    )


def downgrade() -> None:
    op.drop_index(
        op.f("ix_platform_admin_sessions_admin_id"),
        table_name="platform_admin_sessions",
    )
    op.drop_table("platform_admin_sessions")
