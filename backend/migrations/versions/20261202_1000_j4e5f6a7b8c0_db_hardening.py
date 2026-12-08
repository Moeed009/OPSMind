from __future__ import annotations

from collections.abc import Sequence

from alembic import op

revision: str = "j4e5f6a7b8c0"
down_revision: str | None = "i3d4e5f6a7b9"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.execute(
        """
        WITH ranked AS (
            SELECT id,
                   row_number() OVER (
                       PARTITION BY tenant_id, provider, external_account_id
                       ORDER BY updated_at DESC, created_at DESC, id
                   ) AS rn
            FROM connections
            WHERE department_id IS NULL AND status <> 'revoked' AND external_account_id IS NOT NULL
        )
        UPDATE connections c
        SET status = 'revoked', credentials_ciphertext = NULL, credentials_key_id = NULL, sync_cursor = NULL
        FROM ranked r
        WHERE c.id = r.id AND r.rn > 1
        """
    )
    op.execute(
        """
        CREATE UNIQUE INDEX IF NOT EXISTS uq_connections_company_wide_account
        ON connections (tenant_id, provider, external_account_id)
        WHERE department_id IS NULL AND status <> 'revoked'
        """
    )
    op.execute(
        """
        DO $$
        DECLARE r text;
        BEGIN
            FOREACH r IN ARRAY ARRAY['anon', 'authenticated'] LOOP
                IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = r) THEN
                    EXECUTE format('REVOKE ALL ON TABLE workflow_templates FROM %I', r);
                    EXECUTE format('REVOKE ALL ON TABLE stripe_webhook_events FROM %I', r);
                END IF;
            END LOOP;
        END $$;
        """
    )


def downgrade() -> None:
    op.execute("DROP INDEX IF EXISTS uq_connections_company_wide_account")
