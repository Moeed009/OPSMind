from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "s3b4c5d6e7f9"
down_revision: str | None = "r2a3b4c5d6e8"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.execute(
        """
        DO $$
        DECLARE c TEXT;
        BEGIN
            SELECT conname INTO c
            FROM pg_constraint
            WHERE conrelid = 'subscriptions'::regclass
              AND contype = 'c'
              AND pg_get_constraintdef(oid) ILIKE '%status%';
            IF c IS NOT NULL THEN
                EXECUTE format('ALTER TABLE subscriptions DROP CONSTRAINT %I', c);
            END IF;
        END $$;
        """
    )
    op.create_check_constraint(
        "subscription_status",
        "subscriptions",
        "status IN ('incomplete', 'trialing', 'active', 'past_due', 'canceled')",
    )

    op.add_column("subscriptions", sa.Column("amount_minor", sa.BigInteger(), nullable=True))
    op.add_column("subscriptions", sa.Column("currency", sa.String(length=3), nullable=True))
    op.add_column("subscriptions", sa.Column("billing_interval", sa.String(length=20), nullable=True))
    op.add_column("subscriptions", sa.Column("started_at", sa.DateTime(timezone=True), nullable=True))
    op.add_column("subscriptions", sa.Column("ended_at", sa.DateTime(timezone=True), nullable=True))
    op.add_column("subscriptions", sa.Column("trial_start", sa.DateTime(timezone=True), nullable=True))
    op.add_column("subscriptions", sa.Column("trial_end", sa.DateTime(timezone=True), nullable=True))

    op.add_column(
        "billing_invoices",
        sa.Column("stripe_subscription_id", sa.String(length=255), nullable=True),
    )
    op.add_column(
        "billing_invoices",
        sa.Column("period_start", sa.DateTime(timezone=True), nullable=True),
    )
    op.add_column(
        "billing_invoices",
        sa.Column("period_end", sa.DateTime(timezone=True), nullable=True),
    )
    op.add_column(
        "billing_invoices",
        sa.Column("paid_at", sa.DateTime(timezone=True), nullable=True),
    )
    op.add_column(
        "billing_invoices",
        sa.Column("hosted_invoice_url", sa.Text(), nullable=True),
    )
    op.add_column(
        "billing_invoices",
        sa.Column("invoice_pdf", sa.Text(), nullable=True),
    )
    op.create_index(
        op.f("ix_billing_invoices_stripe_subscription_id"),
        "billing_invoices",
        ["stripe_subscription_id"],
        unique=False,
    )


def downgrade() -> None:
    op.drop_index(
        op.f("ix_billing_invoices_stripe_subscription_id"),
        table_name="billing_invoices",
    )
    op.drop_column("billing_invoices", "invoice_pdf")
    op.drop_column("billing_invoices", "hosted_invoice_url")
    op.drop_column("billing_invoices", "paid_at")
    op.drop_column("billing_invoices", "period_end")
    op.drop_column("billing_invoices", "period_start")
    op.drop_column("billing_invoices", "stripe_subscription_id")

    op.drop_column("subscriptions", "trial_end")
    op.drop_column("subscriptions", "trial_start")
    op.drop_column("subscriptions", "ended_at")
    op.drop_column("subscriptions", "started_at")
    op.drop_column("subscriptions", "billing_interval")
    op.drop_column("subscriptions", "currency")
    op.drop_column("subscriptions", "amount_minor")
    op.drop_constraint("subscription_status", "subscriptions", type_="check")
    op.create_check_constraint(
        "subscription_status",
        "subscriptions",
        "status IN ('incomplete', 'active', 'past_due', 'canceled')",
    )
