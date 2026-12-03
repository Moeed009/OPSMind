"""sync schema drift, stripe webhook idempotency, prefs, and workflow review fields

Revision ID: g1b2c3d4e5f7
Revises: f1a2b3c4d5e6
Create Date: 2026-12-01 10:35:00.000000

"""
from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

# revision identifiers, used by Alembic.
revision: str = "g1b2c3d4e5f7"
down_revision: str | None = "f1a2b3c4d5e6"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    # 1. Reconcile connections 4-column unique constraint (safe for both fresh and live DB)
    op.execute(
        "ALTER TABLE connections DROP CONSTRAINT IF EXISTS uq_connections_tenant_id_provider_external_account_id"
    )
    op.execute(
        "ALTER TABLE connections DROP CONSTRAINT IF EXISTS uq_connections_tenant_id_department_id_provider_external_account_id"
    )
    op.execute(
        "ALTER TABLE connections DROP CONSTRAINT IF EXISTS uq_connections_tenant_dept_provider_account"
    )
    op.create_unique_constraint(
        "uq_connections_tenant_dept_provider_account",
        "connections",
        ["tenant_id", "department_id", "provider", "external_account_id"],
    )

    # 2. Recreate ix_runs_active to match Run model predicate
    op.execute("DROP INDEX IF EXISTS ix_runs_active")
    op.create_index(
        "ix_runs_active",
        "runs",
        ["tenant_id", "status"],
        unique=False,
        postgresql_where=sa.text(
            "status IN ('queued', 'running', 'waiting_timer', 'waiting_human', 'waiting_approval', 'needs_review', 'retrying')"
        ),
    )

    # 3. Align ai_runs and workflow_approvals department FKs with ondelete='SET NULL'
    op.drop_constraint(
        "fk_ai_runs_tenant_id_department_id_departments",
        "ai_runs",
        type_="foreignkey",
    )
    op.create_foreign_key(
        "fk_ai_runs_tenant_id_department_id_departments",
        "ai_runs",
        "departments",
        ["tenant_id", "department_id"],
        ["tenant_id", "id"],
        ondelete="SET NULL",
    )

    op.drop_constraint(
        "fk_workflow_approvals_tenant_id_department_id_departments",
        "workflow_approvals",
        type_="foreignkey",
    )
    op.create_foreign_key(
        "fk_workflow_approvals_tenant_id_department_id_departments",
        "workflow_approvals",
        "departments",
        ["tenant_id", "department_id"],
        ["tenant_id", "id"],
        ondelete="SET NULL",
    )

    # 4. Drop redundant unique index on email_settings.tenant_id (keep uq_email_settings_tenant_id)
    op.execute("DROP INDEX IF EXISTS ix_email_settings_tenant_id")

    # 5. Scope workflows active name uniqueness to (tenant_id, department_id, name) WHERE archived_at IS NULL
    op.execute("ALTER TABLE workflows DROP CONSTRAINT IF EXISTS uq_workflows_tenant_id_name")
    op.create_index(
        "uq_workflows_tenant_dept_active_name",
        "workflows",
        ["tenant_id", "department_id", "name"],
        unique=True,
        postgresql_where=sa.text("archived_at IS NULL"),
    )

    # 6. Add memberships.notification_preferences
    op.add_column(
        "memberships",
        sa.Column(
            "notification_preferences",
            postgresql.JSONB(astext_type=sa.Text()),
            nullable=False,
            server_default=sa.text("'{}'::jsonb"),
        ),
    )

    # 7. Add workflow_versions.reviewed_by and reviewed_at
    op.add_column(
        "workflow_versions",
        sa.Column("reviewed_by", sa.Uuid(), nullable=True),
    )
    op.add_column(
        "workflow_versions",
        sa.Column("reviewed_at", sa.DateTime(timezone=True), nullable=True),
    )
    op.create_foreign_key(
        "fk_workflow_versions_reviewed_by_users",
        "workflow_versions",
        "users",
        ["reviewed_by"],
        ["id"],
        ondelete="SET NULL",
    )

    # 8. Create global stripe_webhook_events table for atomic idempotency (no RLS)
    op.create_table(
        "stripe_webhook_events",
        sa.Column("stripe_event_id", sa.Text(), nullable=False),
        sa.Column("event_type", sa.Text(), nullable=False),
        sa.Column("tenant_id", sa.Uuid(), nullable=True),
        sa.Column(
            "processed_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.PrimaryKeyConstraint("stripe_event_id", name="pk_stripe_webhook_events"),
    )
    op.execute("GRANT SELECT, INSERT ON stripe_webhook_events TO opsmind_app")

    # 9. SECURITY DEFINER function for webhook tenant lookup under RLS
    op.execute(
        """
        CREATE OR REPLACE FUNCTION app_find_tenant_by_stripe_ids(
            p_subscription_id text,
            p_customer_id text
        )
        RETURNS uuid
        LANGUAGE sql
        STABLE
        SECURITY DEFINER
        SET search_path = public, pg_temp
        AS $$
            SELECT tenant_id
            FROM subscriptions
            WHERE (p_subscription_id IS NOT NULL AND p_subscription_id <> '' AND stripe_subscription_id = p_subscription_id)
               OR (p_customer_id IS NOT NULL AND p_customer_id <> '' AND stripe_customer_id = p_customer_id)
            ORDER BY updated_at DESC
            LIMIT 1;
        $$;
        REVOKE ALL ON FUNCTION app_find_tenant_by_stripe_ids(text, text) FROM PUBLIC;
        GRANT EXECUTE ON FUNCTION app_find_tenant_by_stripe_ids(text, text) TO opsmind_app;
        """
    )

    # 10. Drop unused SECURITY DEFINER function app_find_user_by_email
    op.execute("DROP FUNCTION IF EXISTS app_find_user_by_email(text)")


def downgrade() -> None:
    op.execute("DROP FUNCTION IF EXISTS app_find_tenant_by_stripe_ids(text, text)")
    op.drop_table("stripe_webhook_events")

    op.drop_constraint(
        "fk_workflow_versions_reviewed_by_users",
        "workflow_versions",
        type_="foreignkey",
    )
    op.drop_column("workflow_versions", "reviewed_at")
    op.drop_column("workflow_versions", "reviewed_by")
    op.drop_column("memberships", "notification_preferences")

    op.drop_index("uq_workflows_tenant_dept_active_name", table_name="workflows")
    op.create_unique_constraint("uq_workflows_tenant_id_name", "workflows", ["tenant_id", "name"])

    op.create_index("ix_email_settings_tenant_id", "email_settings", ["tenant_id"], unique=True)

    op.drop_constraint(
        "fk_workflow_approvals_tenant_id_department_id_departments",
        "workflow_approvals",
        type_="foreignkey",
    )
    op.create_foreign_key(
        "fk_workflow_approvals_tenant_id_department_id_departments",
        "workflow_approvals",
        "departments",
        ["tenant_id", "department_id"],
        ["tenant_id", "id"],
    )

    op.drop_constraint(
        "fk_ai_runs_tenant_id_department_id_departments",
        "ai_runs",
        type_="foreignkey",
    )
    op.create_foreign_key(
        "fk_ai_runs_tenant_id_department_id_departments",
        "ai_runs",
        "departments",
        ["tenant_id", "department_id"],
        ["tenant_id", "id"],
    )

    op.drop_index("ix_runs_active", table_name="runs")
    op.create_index(
        "ix_runs_active",
        "runs",
        ["tenant_id", "status", "created_at"],
        unique=False,
        postgresql_where=sa.text(
            "status IN ('queued', 'running', 'waiting_timer', 'waiting_human', 'retrying')"
        ),
    )

    op.execute(
        "ALTER TABLE connections DROP CONSTRAINT IF EXISTS uq_connections_tenant_dept_provider_account"
    )
    op.create_unique_constraint(
        "uq_connections_tenant_id_provider_external_account_id",
        "connections",
        ["tenant_id", "provider", "external_account_id"],
    )
