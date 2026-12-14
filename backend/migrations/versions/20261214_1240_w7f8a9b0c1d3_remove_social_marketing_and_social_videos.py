"""remove social marketing department type, social connectors, and social_videos table

Revision ID: w7f8a9b0c1d3
Revises: v6e7f8a9b0c2
Create Date: 2026-12-14 12:40:00.000000+00:00
"""

from collections.abc import Sequence

from alembic import op

revision: str = "w7f8a9b0c1d3"
down_revision: str | Sequence[str] | None = "v6e7f8a9b0c2"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_CORE_DEPT_CHECK = (
    "department_type IN ('support', 'finance', 'sales', 'legal', 'operations')"
)
_SOCIAL_DEPT_CHECK = (
    "department_type IN ('support', 'finance', 'sales', 'legal', 'operations', 'marketing')"
)

_CORE_PROVIDER_CHECK = (
    "provider IN ('gmail', 'google_drive', 'google_calendar', 'google_sheets', "
    "'slack', 'hubspot', 'zoho_books') "
    "OR (status = 'revoked' AND credentials_ciphertext IS NULL)"
)
_SOCIAL_PROVIDER_CHECK = (
    "provider IN ('gmail', 'google_drive', 'google_calendar', 'google_sheets', "
    "'slack', 'hubspot', 'zoho_books', 'linkedin', 'facebook', 'instagram') "
    "OR (status = 'revoked' AND credentials_ciphertext IS NULL)"
)


def upgrade() -> None:
    # 1. Remove social_videos table and its RLS policy / indexes
    op.execute("DROP POLICY IF EXISTS tenant_isolation ON social_videos")
    op.execute("DROP TABLE IF EXISTS social_videos CASCADE")

    # 2. Remove tenant_limit_overrides.max_social_videos and restore check constraint
    op.execute(
        "ALTER TABLE tenant_limit_overrides DROP CONSTRAINT IF EXISTS ck_tenant_limit_overrides_non_negative"
    )
    op.execute(
        "ALTER TABLE tenant_limit_overrides DROP CONSTRAINT IF EXISTS "
        "ck_tenant_limit_overrides_ck_tenant_limit_overrides_non_240b"
    )
    op.execute(
        "ALTER TABLE tenant_limit_overrides DROP COLUMN IF EXISTS max_social_videos"
    )
    op.execute(
        "ALTER TABLE tenant_limit_overrides ADD CONSTRAINT ck_tenant_limit_overrides_non_negative CHECK ("
        "coalesce(max_members, 0) >= 0 AND coalesce(max_active_workflows, 0) >= 0 "
        "AND coalesce(max_monthly_runs, 0) >= 0 AND coalesce(monthly_ai_cost_cap_usd, 0) >= 0"
        ")"
    )

    # 3. Clean up any existing Social Marketing departments, connections, and templates.
    # Detach child rows explicitly before deleting departments because composite FKs
    # (tenant_id, department_id) ON DELETE SET NULL would attempt to null NOT NULL tenant_id.
    op.execute(
        "DELETE FROM workflow_templates WHERE key IN ('social_auto_post', 'social_uploaded_video_suite')"
    )
    op.execute(
        "UPDATE workflow_versions SET trigger_connection_id = NULL "
        "WHERE trigger_connection_id IN ("
        "SELECT id FROM connections WHERE provider IN ('linkedin', 'facebook', 'instagram')"
        ")"
    )
    op.execute(
        "UPDATE workflow_versions SET status = 'archived' "
        "WHERE workflow_id IN ("
        "SELECT id FROM workflows WHERE department_id IN ("
        "SELECT id FROM departments WHERE department_type = 'marketing'"
        "))"
    )
    op.execute(
        "DELETE FROM workflow_approvals "
        "WHERE department_id IN (SELECT id FROM departments WHERE department_type = 'marketing')"
    )
    op.execute(
        "UPDATE workflows SET archived_at = COALESCE(archived_at, NOW()), department_id = NULL "
        "WHERE department_id IN (SELECT id FROM departments WHERE department_type = 'marketing')"
    )
    op.execute(
        "UPDATE runs SET department_id = NULL "
        "WHERE department_id IN (SELECT id FROM departments WHERE department_type = 'marketing')"
    )
    op.execute(
        "UPDATE ai_runs SET department_id = NULL "
        "WHERE department_id IN (SELECT id FROM departments WHERE department_type = 'marketing')"
    )
    op.execute(
        "UPDATE usage_records SET department_id = NULL "
        "WHERE department_id IN (SELECT id FROM departments WHERE department_type = 'marketing')"
    )
    op.execute(
        "UPDATE notifications SET department_id = NULL "
        "WHERE department_id IN (SELECT id FROM departments WHERE department_type = 'marketing')"
    )
    op.execute(
        "UPDATE events SET department_id = NULL "
        "WHERE department_id IN (SELECT id FROM departments WHERE department_type = 'marketing')"
    )
    op.execute(
        "UPDATE documents SET department_id = NULL, scope = 'company_shared' "
        "WHERE department_id IN (SELECT id FROM departments WHERE department_type = 'marketing')"
    )
    op.execute(
        "DELETE FROM connections WHERE provider IN ('linkedin', 'facebook', 'instagram')"
    )
    op.execute(
        "UPDATE connections SET status = 'revoked', credentials_ciphertext = NULL, department_id = NULL "
        "WHERE department_id IN (SELECT id FROM departments WHERE department_type = 'marketing')"
    )
    op.execute(
        "DELETE FROM department_members "
        "WHERE department_id IN (SELECT id FROM departments WHERE department_type = 'marketing')"
    )
    op.execute("DELETE FROM departments WHERE department_type = 'marketing'")

    # 4. Restore 5 core departments & 7 core connector providers constraints
    op.execute(
        "ALTER TABLE connections DROP CONSTRAINT IF EXISTS ck_connections_provider"
    )
    op.execute(
        "ALTER TABLE connections DROP CONSTRAINT IF EXISTS ck_connections_ck_connections_provider"
    )
    op.execute(
        f"ALTER TABLE connections ADD CONSTRAINT ck_connections_provider CHECK ({_CORE_PROVIDER_CHECK})"
    )
    op.execute(
        "ALTER TABLE departments DROP CONSTRAINT IF EXISTS ck_departments_department_type"
    )
    op.execute(
        "ALTER TABLE departments DROP CONSTRAINT IF EXISTS ck_departments_ck_departments_department_type"
    )
    op.execute(
        f"ALTER TABLE departments ADD CONSTRAINT ck_departments_department_type CHECK ({_CORE_DEPT_CHECK})"
    )


def downgrade() -> None:
    op.execute(
        "ALTER TABLE departments DROP CONSTRAINT IF EXISTS ck_departments_department_type"
    )
    op.execute(
        "ALTER TABLE departments DROP CONSTRAINT IF EXISTS ck_departments_ck_departments_department_type"
    )
    op.execute(
        f"ALTER TABLE departments ADD CONSTRAINT ck_departments_department_type CHECK ({_SOCIAL_DEPT_CHECK})"
    )
    op.execute(
        "ALTER TABLE connections DROP CONSTRAINT IF EXISTS ck_connections_provider"
    )
    op.execute(
        "ALTER TABLE connections DROP CONSTRAINT IF EXISTS ck_connections_ck_connections_provider"
    )
    op.execute(
        f"ALTER TABLE connections ADD CONSTRAINT ck_connections_provider CHECK ({_SOCIAL_PROVIDER_CHECK})"
    )
