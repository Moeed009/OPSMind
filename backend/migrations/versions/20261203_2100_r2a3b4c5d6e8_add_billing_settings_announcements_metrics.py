from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = 'r2a3b4c5d6e8'
down_revision: str | None = 'q1f2a3b4c5d7'
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_TENANT_TABLES = ("tenant_limit_overrides", "billing_invoices", "billing_refunds")
_PLATFORM_TABLES = ("platform_settings", "platform_announcements", "platform_metric_snapshots")


def _secure() -> None:
    for table in _TENANT_TABLES + _PLATFORM_TABLES:
        op.execute(f"ALTER TABLE {table} ENABLE ROW LEVEL SECURITY")
        op.execute(
            f"""
            REVOKE ALL ON TABLE {table} FROM PUBLIC;
            DO $$
            DECLARE r TEXT;
            BEGIN
                FOREACH r IN ARRAY ARRAY['opsmind_app', 'anon', 'authenticated'] LOOP
                    IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = r) THEN
                        EXECUTE format('REVOKE ALL ON TABLE {table} FROM %I', r);
                    END IF;
                END LOOP;
            END $$;
            """
        )
    for table in _TENANT_TABLES:
        op.execute(f"ALTER TABLE {table} FORCE ROW LEVEL SECURITY")
        op.execute(
            f"CREATE POLICY tenant_isolation ON {table} "
            "USING (tenant_id = (SELECT app_tenant_id())) "
            "WITH CHECK (tenant_id = (SELECT app_tenant_id()))"
        )
    op.execute("GRANT SELECT ON tenant_limit_overrides TO opsmind_app")
    op.execute("GRANT SELECT, INSERT, UPDATE ON billing_invoices TO opsmind_app")
    op.execute(
        "GRANT SELECT (signup_open, default_plan, maintenance_mode, maintenance_message) "
        "ON platform_settings TO opsmind_app"
    )
    op.execute(
        "CREATE POLICY read_settings ON platform_settings FOR SELECT TO opsmind_app USING (true)"
    )
    op.execute(
        "GRANT SELECT (id, title, body, severity, starts_at, ends_at, archived_at, audience_tenant_ids) "
        "ON platform_announcements TO opsmind_app"
    )
    op.execute(
        "CREATE POLICY read_current ON platform_announcements FOR SELECT TO opsmind_app USING ("
        "app_tenant_id() IS NOT NULL AND archived_at IS NULL AND starts_at <= now() "
        "AND (ends_at IS NULL OR ends_at > now()) "
        "AND (audience_tenant_ids IS NULL OR app_tenant_id() = ANY (audience_tenant_ids)))"
    )
    op.execute("INSERT INTO platform_settings DEFAULT VALUES")


def upgrade() -> None:
    op.create_table('platform_metric_snapshots',
    sa.Column('day', sa.Date(), nullable=False),
    sa.Column('companies_total', sa.Integer(), nullable=False),
    sa.Column('companies_active', sa.Integer(), nullable=False),
    sa.Column('mrr_minor', sa.BigInteger(), nullable=False),
    sa.Column('plan_counts', postgresql.JSONB(astext_type=sa.Text()), nullable=False),
    sa.PrimaryKeyConstraint('day', name=op.f('pk_platform_metric_snapshots'))
    )
    op.create_table('billing_invoices',
    sa.Column('stripe_invoice_id', sa.String(length=255), nullable=False),
    sa.Column('stripe_payment_intent_id', sa.String(length=255), nullable=True),
    sa.Column('number', sa.String(length=100), nullable=True),
    sa.Column('status', sa.String(length=20), nullable=False),
    sa.Column('currency', sa.String(length=3), nullable=False),
    sa.Column('amount_due', sa.BigInteger(), nullable=False),
    sa.Column('amount_paid', sa.BigInteger(), nullable=False),
    sa.Column('amount_refunded', sa.BigInteger(), server_default=sa.text('0'), nullable=False),
    sa.Column('invoiced_at', sa.DateTime(timezone=True), nullable=False),
    sa.Column('last_event_at', sa.DateTime(timezone=True), nullable=False),
    sa.Column('id', sa.Uuid(), server_default=sa.text('gen_random_uuid()'), nullable=False),
    sa.Column('tenant_id', sa.Uuid(), nullable=False),
    sa.CheckConstraint('amount_due >= 0 AND amount_paid >= 0 AND amount_refunded >= 0', name=op.f('ck_billing_invoices_amounts')),
    sa.ForeignKeyConstraint(['tenant_id'], ['tenants.id'], name=op.f('fk_billing_invoices_tenant_id_tenants'), ondelete='CASCADE'),
    sa.PrimaryKeyConstraint('id', name=op.f('pk_billing_invoices')),
    sa.UniqueConstraint('stripe_invoice_id', name=op.f('uq_billing_invoices_stripe_invoice_id'))
    )
    op.create_index(op.f('ix_billing_invoices_stripe_payment_intent_id'), 'billing_invoices', ['stripe_payment_intent_id'], unique=False)
    op.create_index(op.f('ix_billing_invoices_tenant_id'), 'billing_invoices', ['tenant_id'], unique=False)
    op.create_index('ix_billing_invoices_tenant_id_invoiced_at', 'billing_invoices', ['tenant_id', 'invoiced_at'], unique=False)
    op.create_table('platform_announcements',
    sa.Column('title', sa.String(length=120), nullable=False),
    sa.Column('body', sa.String(length=2000), nullable=False),
    sa.Column('severity', sa.String(length=20), nullable=False),
    sa.Column('audience_tenant_ids', postgresql.ARRAY(sa.Uuid()), nullable=True),
    sa.Column('starts_at', sa.DateTime(timezone=True), nullable=False),
    sa.Column('ends_at', sa.DateTime(timezone=True), nullable=True),
    sa.Column('archived_at', sa.DateTime(timezone=True), nullable=True),
    sa.Column('created_by', sa.Uuid(), nullable=True),
    sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.Column('id', sa.Uuid(), server_default=sa.text('gen_random_uuid()'), nullable=False),
    sa.CheckConstraint("severity IN ('info','warning','critical')", name=op.f('ck_platform_announcements_severity')),
    sa.CheckConstraint('ends_at IS NULL OR ends_at > starts_at', name=op.f('ck_platform_announcements_schedule')),
    sa.ForeignKeyConstraint(['created_by'], ['platform_admins.id'], name=op.f('fk_platform_announcements_created_by_platform_admins'), ondelete='SET NULL'),
    sa.PrimaryKeyConstraint('id', name=op.f('pk_platform_announcements'))
    )
    op.create_table('platform_settings',
    sa.Column('singleton_key', sa.Boolean(), server_default=sa.text('true'), nullable=False),
    sa.Column('signup_open', sa.Boolean(), server_default=sa.text('true'), nullable=False),
    sa.Column('default_plan', sa.String(length=20), server_default='free', nullable=False),
    sa.Column('maintenance_mode', sa.Boolean(), server_default=sa.text('false'), nullable=False),
    sa.Column('maintenance_message', sa.String(length=300), nullable=True),
    sa.Column('alert_thresholds', postgresql.JSONB(astext_type=sa.Text()), server_default=sa.text("'{}'::jsonb"), nullable=False),
    sa.Column('updated_by', sa.Uuid(), nullable=True),
    sa.Column('updated_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.CheckConstraint("default_plan IN ('free','starter','pro')", name=op.f('ck_platform_settings_default_plan')),
    sa.CheckConstraint('singleton_key IS TRUE', name=op.f('ck_platform_settings_singleton_key_true')),
    sa.ForeignKeyConstraint(['updated_by'], ['platform_admins.id'], name=op.f('fk_platform_settings_updated_by_platform_admins'), ondelete='SET NULL'),
    sa.PrimaryKeyConstraint('singleton_key', name=op.f('pk_platform_settings'))
    )
    op.create_table('tenant_limit_overrides',
    sa.Column('id', sa.Uuid(), nullable=False),
    sa.Column('max_members', sa.Integer(), nullable=True),
    sa.Column('max_active_workflows', sa.Integer(), nullable=True),
    sa.Column('max_monthly_runs', sa.Integer(), nullable=True),
    sa.Column('monthly_ai_cost_cap_usd', sa.Numeric(precision=12, scale=4), nullable=True),
    sa.Column('updated_by', sa.Uuid(), nullable=True),
    sa.Column('updated_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.Column('tenant_id', sa.Uuid(), nullable=False),
    sa.CheckConstraint('coalesce(max_members, 0) >= 0 AND coalesce(max_active_workflows, 0) >= 0 AND coalesce(max_monthly_runs, 0) >= 0 AND coalesce(monthly_ai_cost_cap_usd, 0) >= 0', name=op.f('ck_tenant_limit_overrides_non_negative')),
    sa.ForeignKeyConstraint(['tenant_id'], ['tenants.id'], name=op.f('fk_tenant_limit_overrides_tenant_id_tenants'), ondelete='CASCADE'),
    sa.ForeignKeyConstraint(['updated_by'], ['platform_admins.id'], name=op.f('fk_tenant_limit_overrides_updated_by_platform_admins'), ondelete='SET NULL'),
    sa.PrimaryKeyConstraint('id', name=op.f('pk_tenant_limit_overrides')),
    sa.UniqueConstraint('tenant_id', name=op.f('uq_tenant_limit_overrides_tenant_id'))
    )
    op.create_index(op.f('ix_tenant_limit_overrides_tenant_id'), 'tenant_limit_overrides', ['tenant_id'], unique=False)
    op.create_table('billing_refunds',
    sa.Column('id', sa.Uuid(), nullable=False),
    sa.Column('invoice_id', sa.Uuid(), nullable=False),
    sa.Column('amount', sa.BigInteger(), nullable=False),
    sa.Column('stripe_refund_id', sa.String(length=255), nullable=False),
    sa.Column('created_by', sa.Uuid(), nullable=True),
    sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.Column('tenant_id', sa.Uuid(), nullable=False),
    sa.CheckConstraint('amount > 0', name=op.f('ck_billing_refunds_amount_positive')),
    sa.ForeignKeyConstraint(['created_by'], ['platform_admins.id'], name=op.f('fk_billing_refunds_created_by_platform_admins'), ondelete='SET NULL'),
    sa.ForeignKeyConstraint(['invoice_id'], ['billing_invoices.id'], name=op.f('fk_billing_refunds_invoice_id_billing_invoices'), ondelete='CASCADE'),
    sa.ForeignKeyConstraint(['tenant_id'], ['tenants.id'], name=op.f('fk_billing_refunds_tenant_id_tenants'), ondelete='CASCADE'),
    sa.PrimaryKeyConstraint('id', name=op.f('pk_billing_refunds')),
    sa.UniqueConstraint('stripe_refund_id', name=op.f('uq_billing_refunds_stripe_refund_id'))
    )
    op.create_index(op.f('ix_billing_refunds_invoice_id'), 'billing_refunds', ['invoice_id'], unique=False)
    op.create_index(op.f('ix_billing_refunds_tenant_id'), 'billing_refunds', ['tenant_id'], unique=False)
    op.add_column('subscriptions', sa.Column('last_event_at', sa.DateTime(timezone=True), nullable=True))
    _secure()


def downgrade() -> None:
    op.drop_column('subscriptions', 'last_event_at')
    op.drop_index(op.f('ix_billing_refunds_tenant_id'), table_name='billing_refunds')
    op.drop_index(op.f('ix_billing_refunds_invoice_id'), table_name='billing_refunds')
    op.drop_table('billing_refunds')
    op.drop_index(op.f('ix_tenant_limit_overrides_tenant_id'), table_name='tenant_limit_overrides')
    op.drop_table('tenant_limit_overrides')
    op.drop_table('platform_settings')
    op.drop_table('platform_announcements')
    op.drop_index('ix_billing_invoices_tenant_id_invoiced_at', table_name='billing_invoices')
    op.drop_index(op.f('ix_billing_invoices_tenant_id'), table_name='billing_invoices')
    op.drop_index(op.f('ix_billing_invoices_stripe_payment_intent_id'), table_name='billing_invoices')
    op.drop_table('billing_invoices')
    op.drop_table('platform_metric_snapshots')
