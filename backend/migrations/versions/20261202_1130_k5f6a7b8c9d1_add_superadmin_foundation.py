"""Add Super Admin foundation: platform_admins, platform_security_logs, tenant lifecycle, and DB guards.

Revision ID: k5f6a7b8c9d1
Revises: j4e5f6a7b8c0
Create Date: 2026-12-02 11:30:00.000000
"""
from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "k5f6a7b8c9d1"
down_revision: str | None = "j4e5f6a7b8c0"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    # 1. Tenant lifecycle columns
    op.add_column(
        "tenants",
        sa.Column(
            "status",
            sa.Enum(
                "active",
                "suspended",
                "soft_deleted",
                name="tenant_status",
                native_enum=False,
                length=32,
                create_constraint=True,
            ),
            nullable=False,
            server_default=sa.text("'active'"),
        ),
    )
    op.add_column("tenants", sa.Column("suspended_at", sa.DateTime(timezone=True), nullable=True))
    op.add_column("tenants", sa.Column("suspended_reason", sa.Text(), nullable=True))
    op.add_column("tenants", sa.Column("deleted_at", sa.DateTime(timezone=True), nullable=True))
    op.add_column("tenants", sa.Column("deleted_reason", sa.Text(), nullable=True))

    # 2. User session revocation timestamp
    op.add_column(
        "users",
        sa.Column("sessions_revoked_at", sa.DateTime(timezone=True), nullable=True),
    )

    # 3. Singleton platform_admins table (outside users/memberships, no tenant_id)
    op.create_table(
        "platform_admins",
        sa.Column(
            "id",
            sa.Uuid(),
            server_default=sa.text("gen_random_uuid()"),
            nullable=False,
        ),
        sa.Column("supabase_user_id", sa.Uuid(), nullable=False),
        sa.Column("email", sa.String(length=320), nullable=False),
        sa.Column("full_name", sa.String(length=200), nullable=True),
        sa.Column(
            "singleton_key",
            sa.Boolean(),
            server_default=sa.text("true"),
            nullable=False,
        ),
        sa.Column("sessions_revoked_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column("last_login_at", sa.DateTime(timezone=True), nullable=True),
        sa.CheckConstraint("email = lower(email)", name="ck_platform_admins_email_lowercase"),
        sa.CheckConstraint("singleton_key IS TRUE", name="ck_platform_admins_singleton_key_true"),
        sa.PrimaryKeyConstraint("id", name="pk_platform_admins"),
        sa.UniqueConstraint("email", name="uq_platform_admins_email"),
        sa.UniqueConstraint("singleton_key", name="uq_platform_admins_singleton_key"),
        sa.UniqueConstraint("supabase_user_id", name="uq_platform_admins_supabase_user_id"),
    )

    # 4. Append-only platform_security_logs table (no tenant_id, no RLS exposure)
    op.create_table(
        "platform_security_logs",
        sa.Column(
            "id",
            sa.Uuid(),
            server_default=sa.text("gen_random_uuid()"),
            nullable=False,
        ),
        sa.Column("actor_admin_id", sa.Uuid(), nullable=True),
        sa.Column("actor_email", sa.String(length=320), nullable=True),
        sa.Column("action", sa.String(length=100), nullable=False),
        sa.Column("target_type", sa.String(length=64), nullable=True),
        sa.Column("target_id", sa.String(length=128), nullable=True),
        sa.Column(
            "outcome",
            sa.String(length=32),
            server_default=sa.text("'succeeded'"),
            nullable=False,
        ),
        sa.Column("ip_address", sa.String(length=64), nullable=True),
        sa.Column("user_agent", sa.String(length=512), nullable=True),
        sa.Column(
            "details",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default=sa.text("'{}'::jsonb"),
            nullable=False,
        ),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.PrimaryKeyConstraint("id", name="pk_platform_security_logs"),
    )
    op.create_index(
        "ix_platform_security_logs_created_at",
        "platform_security_logs",
        ["created_at"],
        unique=False,
    )
    op.create_index(
        "ix_platform_security_logs_action_created_at",
        "platform_security_logs",
        ["action", "created_at"],
        unique=False,
    )

    # 5. Strict privilege separation & append-only / singleton triggers
    op.execute(
        """
        REVOKE ALL ON TABLE platform_admins FROM PUBLIC;
        REVOKE ALL ON TABLE platform_security_logs FROM PUBLIC;

        DO $$
        DECLARE r text;
        BEGIN
            FOREACH r IN ARRAY ARRAY['opsmind_app', 'anon', 'authenticated'] LOOP
                IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = r) THEN
                    EXECUTE format('REVOKE ALL ON TABLE platform_admins FROM %I', r);
                    EXECUTE format('REVOKE ALL ON TABLE platform_security_logs FROM %I', r);
                END IF;
            END LOOP;
        END $$;

        REVOKE UPDATE, DELETE, TRUNCATE ON TABLE platform_security_logs FROM CURRENT_USER;

        CREATE OR REPLACE FUNCTION platform_security_logs_forbid_mutation()
        RETURNS trigger
        LANGUAGE plpgsql
        AS $$
        BEGIN
            RAISE EXCEPTION 'platform_security_logs is append-only: % is prohibited', TG_OP
                USING ERRCODE = '42501';
        END;
        $$;

        CREATE TRIGGER trg_platform_security_logs_append_only
            BEFORE UPDATE OR DELETE OR TRUNCATE ON platform_security_logs
            FOR EACH STATEMENT
            EXECUTE FUNCTION platform_security_logs_forbid_mutation();

        CREATE OR REPLACE FUNCTION platform_admins_protect_singleton()
        RETURNS trigger
        LANGUAGE plpgsql
        AS $$
        BEGIN
            IF TG_OP = 'DELETE' THEN
                RAISE EXCEPTION 'The sole platform Super Admin cannot be deleted'
                    USING ERRCODE = '42501';
            END IF;
            IF NEW.id IS DISTINCT FROM OLD.id
               OR NEW.supabase_user_id IS DISTINCT FROM OLD.supabase_user_id
               OR NEW.singleton_key IS DISTINCT FROM OLD.singleton_key THEN
                RAISE EXCEPTION 'Platform Super Admin identity columns cannot be reassigned or disabled'
                    USING ERRCODE = '42501';
            END IF;
            RETURN NEW;
        END;
        $$;

        CREATE TRIGGER trg_protect_platform_admin
            BEFORE UPDATE OR DELETE ON platform_admins
            FOR EACH ROW
            EXECUTE FUNCTION platform_admins_protect_singleton();

        CREATE OR REPLACE FUNCTION app_is_platform_admin(
            p_user_id uuid DEFAULT NULL,
            p_email text DEFAULT NULL
        )
        RETURNS boolean
        LANGUAGE sql
        STABLE
        SECURITY DEFINER
        SET search_path = public, pg_temp
        AS $$
            SELECT EXISTS (
                SELECT 1
                FROM platform_admins pa
                WHERE (p_user_id IS NOT NULL AND pa.supabase_user_id = p_user_id)
                   OR (p_email IS NOT NULL AND btrim(p_email) <> '' AND pa.email = lower(btrim(p_email)))
            );
        $$;

        REVOKE ALL ON FUNCTION app_is_platform_admin(uuid, text) FROM PUBLIC;
        DO $$
        BEGIN
            IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'opsmind_app') THEN
                EXECUTE 'GRANT EXECUTE ON FUNCTION app_is_platform_admin(uuid, text) TO opsmind_app';
            END IF;
        END $$;

        CREATE OR REPLACE FUNCTION forbid_superadmin_in_tenant_tables()
        RETURNS trigger
        LANGUAGE plpgsql
        SECURITY DEFINER
        SET search_path = public, pg_temp
        AS $$
        DECLARE
            check_uid uuid := NULL;
            check_email text := NULL;
        BEGIN
            IF TG_TABLE_NAME = 'users' THEN
                check_uid := NEW.id;
                check_email := NEW.email;
            ELSIF TG_TABLE_NAME IN ('memberships', 'department_members') THEN
                check_uid := NEW.user_id;
            ELSIF TG_TABLE_NAME = 'invitations' THEN
                check_email := NEW.email;
            END IF;

            IF app_is_platform_admin(check_uid, check_email) THEN
                RAISE EXCEPTION 'Platform Super Admin cannot exist in tenant table %', TG_TABLE_NAME
                    USING ERRCODE = '42501';
            END IF;
            RETURN NEW;
        END;
        $$;

        CREATE TRIGGER trg_users_forbid_superadmin
            BEFORE INSERT OR UPDATE ON users
            FOR EACH ROW
            EXECUTE FUNCTION forbid_superadmin_in_tenant_tables();

        CREATE TRIGGER trg_memberships_forbid_superadmin
            BEFORE INSERT OR UPDATE ON memberships
            FOR EACH ROW
            EXECUTE FUNCTION forbid_superadmin_in_tenant_tables();

        CREATE TRIGGER trg_invitations_forbid_superadmin
            BEFORE INSERT OR UPDATE ON invitations
            FOR EACH ROW
            EXECUTE FUNCTION forbid_superadmin_in_tenant_tables();

        CREATE TRIGGER trg_department_members_forbid_superadmin
            BEFORE INSERT OR UPDATE ON department_members
            FOR EACH ROW
            EXECUTE FUNCTION forbid_superadmin_in_tenant_tables();
        """
    )


def downgrade() -> None:
    op.execute(
        """
        DROP TRIGGER IF EXISTS trg_department_members_forbid_superadmin ON department_members;
        DROP TRIGGER IF EXISTS trg_invitations_forbid_superadmin ON invitations;
        DROP TRIGGER IF EXISTS trg_memberships_forbid_superadmin ON memberships;
        DROP TRIGGER IF EXISTS trg_users_forbid_superadmin ON users;
        DROP FUNCTION IF EXISTS forbid_superadmin_in_tenant_tables();
        DROP FUNCTION IF EXISTS app_is_platform_admin(uuid, text);
        DROP TRIGGER IF EXISTS trg_protect_platform_admin ON platform_admins;
        DROP FUNCTION IF EXISTS platform_admins_protect_singleton();
        DROP TRIGGER IF EXISTS trg_platform_security_logs_append_only ON platform_security_logs;
        DROP FUNCTION IF EXISTS platform_security_logs_forbid_mutation();
        """
    )
    op.drop_index("ix_platform_security_logs_action_created_at", table_name="platform_security_logs")
    op.drop_index("ix_platform_security_logs_created_at", table_name="platform_security_logs")
    op.drop_table("platform_security_logs")
    op.drop_table("platform_admins")
    op.drop_column("users", "sessions_revoked_at")
    op.drop_column("tenants", "deleted_reason")
    op.drop_column("tenants", "deleted_at")
    op.drop_column("tenants", "suspended_reason")
    op.drop_column("tenants", "suspended_at")
    op.execute("ALTER TABLE tenants DROP CONSTRAINT IF EXISTS ck_tenants_tenant_status")
    op.drop_column("tenants", "status")
