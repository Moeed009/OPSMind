from __future__ import annotations

from collections.abc import Sequence

from alembic import op

revision: str = "h2c3d4e5f6a8"
down_revision: str | None = "g1b2c3d4e5f7"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_PROVIDERS_WITHOUT_STRIPE = (
    "('gmail', 'google_drive', 'google_calendar', 'google_sheets', 'slack', 'hubspot', 'zoho_books')"
)
_PROVIDERS_WITH_STRIPE = (
    "('gmail', 'google_drive', 'google_calendar', 'google_sheets', 'slack', 'hubspot', 'stripe', 'zoho_books')"
)


def _set_constraint(providers: str) -> None:
    op.execute(
        f"""
        ALTER TABLE connections DROP CONSTRAINT IF EXISTS ck_connections_provider;
        ALTER TABLE connections ADD CONSTRAINT ck_connections_provider
            CHECK (
                provider IN {providers}
                OR (status = 'revoked' AND credentials_ciphertext IS NULL)
            );
        """
    )


def upgrade() -> None:
    op.execute(
        """
        UPDATE workflow_versions wv
        SET status = 'paused',
            pause_reason = 'Stripe connector removed: replace the Stripe action node(s) before resuming.'
        WHERE wv.status IN ('published', 'testing', 'gate_passed')
          AND EXISTS (
              SELECT 1
              FROM jsonb_array_elements(COALESCE(wv.definition -> 'nodes', '[]'::jsonb)) AS n
              WHERE n ->> 'type' = 'action' AND n ->> 'action' LIKE 'stripe.%'
          )
        """
    )
    op.execute(
        """
        UPDATE connections
        SET status = 'revoked',
            credentials_ciphertext = NULL,
            credentials_key_id = NULL,
            sync_cursor = NULL
        WHERE provider = 'stripe'
          AND (
              EXISTS (SELECT 1 FROM action_logs al WHERE al.connection_id = connections.id)
              OR EXISTS (SELECT 1 FROM events ev WHERE ev.connection_id = connections.id)
          )
        """
    )
    op.execute(
        """
        DELETE FROM connections
        WHERE provider = 'stripe'
          AND NOT EXISTS (SELECT 1 FROM action_logs al WHERE al.connection_id = connections.id)
          AND NOT EXISTS (SELECT 1 FROM events ev WHERE ev.connection_id = connections.id)
        """
    )
    _set_constraint(_PROVIDERS_WITHOUT_STRIPE)


def downgrade() -> None:
    _set_constraint(_PROVIDERS_WITH_STRIPE)
