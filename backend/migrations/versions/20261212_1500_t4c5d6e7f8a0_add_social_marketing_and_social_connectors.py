"""add social marketing department type and linkedin/facebook/instagram connectors

Revision ID: t4c5d6e7f8a0
Revises: s3b4c5d6e7f9
Create Date: 2026-12-12 15:00:00.000000+00:00
"""

from collections.abc import Sequence

from alembic import op

revision: str = "t4c5d6e7f8a0"
down_revision: str | Sequence[str] | None = "s3b4c5d6e7f9"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_NEW_DEPT_CHECK = (
    "department_type IN ('support', 'finance', 'sales', 'legal', 'operations', 'marketing')"
)
_OLD_DEPT_CHECK = (
    "department_type IN ('support', 'finance', 'sales', 'legal', 'operations')"
)

_NEW_PROVIDER_CHECK = (
    "provider IN ('gmail', 'google_drive', 'google_calendar', 'google_sheets', "
    "'slack', 'hubspot', 'zoho_books', 'linkedin', 'facebook', 'instagram') "
    "OR (status = 'revoked' AND credentials_ciphertext IS NULL)"
)
_OLD_PROVIDER_CHECK = (
    "provider IN ('gmail', 'google_drive', 'google_calendar', 'google_sheets', "
    "'slack', 'hubspot', 'zoho_books') "
    "OR (status = 'revoked' AND credentials_ciphertext IS NULL)"
)


def upgrade() -> None:
    op.execute(
        "ALTER TABLE departments DROP CONSTRAINT IF EXISTS ck_departments_department_type"
    )
    op.create_check_constraint(
        "ck_departments_department_type",
        "departments",
        _NEW_DEPT_CHECK,
    )

    op.execute(
        "ALTER TABLE connections DROP CONSTRAINT IF EXISTS ck_connections_provider"
    )
    op.create_check_constraint(
        "ck_connections_provider",
        "connections",
        _NEW_PROVIDER_CHECK,
    )


def downgrade() -> None:
    op.execute(
        "ALTER TABLE connections DROP CONSTRAINT IF EXISTS ck_connections_provider"
    )
    op.create_check_constraint(
        "ck_connections_provider",
        "connections",
        _OLD_PROVIDER_CHECK,
    )

    op.execute(
        "ALTER TABLE departments DROP CONSTRAINT IF EXISTS ck_departments_department_type"
    )
    op.create_check_constraint(
        "ck_departments_department_type",
        "departments",
        _OLD_DEPT_CHECK,
    )
