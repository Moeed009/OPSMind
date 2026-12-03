"""Add Super Admin TOTP MFA columns, recovery codes, and single-use challenge table.

Revision ID: m7b8c9d0e1f3
Revises: l6a7b8c9d0e2
Create Date: 2026-12-03 12:00:00.000000
"""
from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "m7b8c9d0e1f3"
down_revision: str | None = "l6a7b8c9d0e2"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column(
        "platform_admins",
        sa.Column("mfa_enabled", sa.Boolean(), nullable=False, server_default=sa.false()),
    )
    op.add_column(
        "platform_admins",
        sa.Column("mfa_secret_ciphertext", sa.Text(), nullable=True),
    )
    op.add_column(
        "platform_admins",
        sa.Column("mfa_secret_key_id", sa.String(length=64), nullable=True),
    )
    op.add_column(
        "platform_admins",
        sa.Column("mfa_last_totp_step", sa.BigInteger(), nullable=True),
    )
    op.add_column(
        "platform_admins",
        sa.Column("mfa_enrolled_at", sa.DateTime(timezone=True), nullable=True),
    )

    op.create_table(
        "platform_admin_recovery_codes",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("admin_id", sa.Uuid(), nullable=False),
        sa.Column("code_salt", sa.String(length=64), nullable=False),
        sa.Column("code_hash", sa.String(length=128), nullable=False),
        sa.Column("used_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.ForeignKeyConstraint(
            ["admin_id"],
            ["platform_admins.id"],
            name=op.f("fk_platform_admin_recovery_codes_admin_id_platform_admins"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_platform_admin_recovery_codes")),
    )
    op.create_index(
        op.f("ix_platform_admin_recovery_codes_admin_id"),
        "platform_admin_recovery_codes",
        ["admin_id"],
        unique=False,
    )

    op.create_table(
        "platform_admin_mfa_challenges",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("admin_id", sa.Uuid(), nullable=False),
        sa.Column("attempts", sa.Integer(), server_default="0", nullable=False),
        sa.Column("max_attempts", sa.Integer(), server_default="5", nullable=False),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("consumed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.ForeignKeyConstraint(
            ["admin_id"],
            ["platform_admins.id"],
            name=op.f("fk_platform_admin_mfa_challenges_admin_id_platform_admins"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_platform_admin_mfa_challenges")),
    )
    op.create_index(
        op.f("ix_platform_admin_mfa_challenges_admin_id"),
        "platform_admin_mfa_challenges",
        ["admin_id"],
        unique=False,
    )

    op.execute(
        """
        REVOKE ALL ON TABLE platform_admin_recovery_codes, platform_admin_mfa_challenges FROM PUBLIC;
        DO $$
        DECLARE r TEXT;
        BEGIN
            FOREACH r IN ARRAY ARRAY['opsmind_app', 'anon', 'authenticated'] LOOP
                IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = r) THEN
                    EXECUTE format('REVOKE ALL ON TABLE platform_admin_recovery_codes FROM %I', r);
                    EXECUTE format('REVOKE ALL ON TABLE platform_admin_mfa_challenges FROM %I', r);
                END IF;
            END LOOP;
        END $$;
        """
    )


def downgrade() -> None:
    op.drop_index(
        op.f("ix_platform_admin_mfa_challenges_admin_id"),
        table_name="platform_admin_mfa_challenges",
    )
    op.drop_table("platform_admin_mfa_challenges")

    op.drop_index(
        op.f("ix_platform_admin_recovery_codes_admin_id"),
        table_name="platform_admin_recovery_codes",
    )
    op.drop_table("platform_admin_recovery_codes")

    op.drop_column("platform_admins", "mfa_enrolled_at")
    op.drop_column("platform_admins", "mfa_last_totp_step")
    op.drop_column("platform_admins", "mfa_secret_key_id")
    op.drop_column("platform_admins", "mfa_secret_ciphertext")
    op.drop_column("platform_admins", "mfa_enabled")
