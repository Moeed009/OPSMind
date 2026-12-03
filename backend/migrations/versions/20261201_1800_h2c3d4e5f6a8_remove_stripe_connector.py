"""Remove Stripe as a connector provider (Stripe billing is unaffected).

Revision ID: h2c3d4e5f6a8
Revises: g1b2c3d4e5f7
Create Date: 2026-12-01 18:00:00.000000

- Pauses published/testing workflow versions that still contain a `stripe.*` action node.
- Revokes Stripe connections referenced by action_logs/events and wipes their credentials.
- Deletes unreferenced Stripe connections.
- Drops 'stripe' from ck_connections_provider so a live Stripe connection cannot exist again.

Composio-managed Stripe accounts are NOT disconnected on the Composio side by this migration;
disconnect them in the Composio dashboard. `downgrade()` restores the constraint only; deleted
rows, wiped credentials and paused versions are not restored.
"""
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
    # 1. Pause live workflow versions that still call a Stripe action (it is no longer available).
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
    # 2. Revoke referenced Stripe connections and wipe their encrypted credentials.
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
    # 3. Delete unreferenced Stripe connections.
    op.execute(
        """
        DELETE FROM connections
        WHERE provider = 'stripe'
          AND NOT EXISTS (SELECT 1 FROM action_logs al WHERE al.connection_id = connections.id)
          AND NOT EXISTS (SELECT 1 FROM events ev WHERE ev.connection_id = connections.id)
        """
    )
    # 4. A Stripe connection may only exist as a revoked, credential-less historical row.
    _set_constraint(_PROVIDERS_WITHOUT_STRIPE)


def downgrade() -> None:
    _set_constraint(_PROVIDERS_WITH_STRIPE)
