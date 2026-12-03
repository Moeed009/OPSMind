"""Protect platform_admins.email and block TRUNCATE on platform_admins.

Revision ID: l6a7b8c9d0e2
Revises: k5f6a7b8c9d1
Create Date: 2026-12-03 10:00:00.000000
"""
from __future__ import annotations

from collections.abc import Sequence

from alembic import op

revision: str = "l6a7b8c9d0e2"
down_revision: str | None = "k5f6a7b8c9d1"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def _protect_function(email_check: str) -> str:
    return f"""
        CREATE OR REPLACE FUNCTION platform_admins_protect_singleton()
        RETURNS trigger
        LANGUAGE plpgsql
        AS $$
        BEGIN
            IF TG_OP IN ('DELETE', 'TRUNCATE') THEN
                RAISE EXCEPTION 'The sole platform Super Admin cannot be deleted'
                    USING ERRCODE = '42501';
            END IF;
            IF NEW.id IS DISTINCT FROM OLD.id
               OR NEW.supabase_user_id IS DISTINCT FROM OLD.supabase_user_id
               {email_check}
               OR NEW.singleton_key IS DISTINCT FROM OLD.singleton_key THEN
                RAISE EXCEPTION 'Platform Super Admin identity columns cannot be reassigned or disabled'
                    USING ERRCODE = '42501';
            END IF;
            RETURN NEW;
        END;
        $$;
    """


def upgrade() -> None:
    op.execute(_protect_function("OR NEW.email IS DISTINCT FROM OLD.email"))
    op.execute(
        """
        CREATE TRIGGER trg_protect_platform_admin_truncate
            BEFORE TRUNCATE ON platform_admins
            FOR EACH STATEMENT
            EXECUTE FUNCTION platform_admins_protect_singleton()
        """
    )


def downgrade() -> None:
    op.execute("DROP TRIGGER IF EXISTS trg_protect_platform_admin_truncate ON platform_admins")
    op.execute(_protect_function(""))
