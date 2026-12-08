from collections.abc import Sequence

import pgvector.sqlalchemy
import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = '776e7959a2ce'
down_revision: str | None = None
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

TENANT_TABLES = [
    "action_logs", "api_keys", "audit_logs", "connections", "doc_chunks",
    "documents", "eval_results", "eval_sets", "events", "guardrail_events",
    "review_tasks", "run_steps", "runs", "subscriptions", "usage_records",
    "workflow_versions", "workflows",
]
SPECIAL_TABLES = ["memberships", "tenants", "users"]
APPEND_ONLY = {"audit_logs", "guardrail_events", "usage_records"}


def _apply_rls() -> None:
    tenant = "(SELECT app_tenant_id())"
    user = "(SELECT app_user_id())"

    for fn, setting in (
        ("app_tenant_id", "app.current_tenant"),
        ("app_user_id", "app.current_user_id"),
    ):
        op.execute(
            f"CREATE FUNCTION {fn}() RETURNS uuid LANGUAGE sql STABLE AS "
            f"$$ SELECT NULLIF(current_setting('{setting}', true), '')::uuid $$"
        )
        op.execute(f"REVOKE ALL ON FUNCTION {fn}() FROM PUBLIC")
        op.execute(f"GRANT EXECUTE ON FUNCTION {fn}() TO opsmind_app")

    all_tables = [*TENANT_TABLES, *SPECIAL_TABLES]
    for t in all_tables:
        op.execute(f"ALTER TABLE {t} ENABLE ROW LEVEL SECURITY")
        op.execute(f"ALTER TABLE {t} FORCE ROW LEVEL SECURITY")

    for t in TENANT_TABLES:
        op.execute(
            f"CREATE POLICY tenant_isolation ON {t} "
            f"USING (tenant_id = {tenant}) WITH CHECK (tenant_id = {tenant})"
        )

    op.execute(
        f"CREATE POLICY tenant_isolation ON memberships "
        f"USING (tenant_id = {tenant}) WITH CHECK (tenant_id = {tenant})"
    )
    op.execute(
        f"CREATE POLICY own_memberships_read ON memberships FOR SELECT USING (user_id = {user})"
    )

    op.execute(
        f"CREATE POLICY tenant_isolation ON tenants "
        f"USING (id = {tenant}) WITH CHECK (id = {tenant})"
    )
    op.execute(
        f"CREATE POLICY member_tenants_read ON tenants FOR SELECT "
        f"USING (id IN (SELECT tenant_id FROM memberships WHERE user_id = {user}))"
    )

    op.execute(
        f"CREATE POLICY self_access ON users USING (id = {user}) WITH CHECK (id = {user})"
    )
    op.execute(
        f"CREATE POLICY tenant_peers_read ON users FOR SELECT USING (EXISTS ("
        f"SELECT 1 FROM memberships m WHERE m.user_id = users.id AND m.tenant_id = {tenant}))"
    )

    op.execute("GRANT USAGE ON SCHEMA public TO opsmind_app")
    for t in all_tables:
        privs = "SELECT, INSERT" if t in APPEND_ONLY else "SELECT, INSERT, UPDATE, DELETE"
        op.execute(f"GRANT {privs} ON {t} TO opsmind_app")

    op.execute(
        """
        DO $$
        DECLARE r text;
        BEGIN
          FOREACH r IN ARRAY ARRAY['anon', 'authenticated'] LOOP
            IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = r) THEN
              EXECUTE 'REVOKE ALL ON ALL TABLES IN SCHEMA public FROM ' || quote_ident(r);
              EXECUTE 'REVOKE ALL ON FUNCTION app_tenant_id(), app_user_id() FROM '
                      || quote_ident(r);
              EXECUTE 'ALTER DEFAULT PRIVILEGES IN SCHEMA public REVOKE ALL ON TABLES FROM '
                      || quote_ident(r);
            END IF;
          END LOOP;
        END $$;
        """
    )


def upgrade() -> None:
    op.execute(
        """
        DO $$ BEGIN
          IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'opsmind_app') THEN
            RAISE EXCEPTION 'role opsmind_app must exist before this migration';
          END IF;
        END $$;
        """
    )
    op.execute("CREATE EXTENSION IF NOT EXISTS vector WITH SCHEMA public")

    op.create_table('tenants',
    sa.Column('name', sa.String(length=200), nullable=False),
    sa.Column('slug', sa.String(length=63), nullable=False),
    sa.Column('region', sa.Enum('eu', 'us', name='region', native_enum=False, create_constraint=True, length=32), nullable=False),
    sa.Column('plan', sa.Enum('free', 'starter', 'pro', name='plan', native_enum=False, create_constraint=True, length=32), server_default='free', nullable=False),
    sa.Column('monthly_ai_cost_cap_usd', sa.Numeric(precision=12, scale=4), server_default=sa.text('5.0000'), nullable=False),
    sa.Column('id', sa.Uuid(), server_default=sa.text('gen_random_uuid()'), nullable=False),
    sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.Column('updated_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.CheckConstraint("slug ~ '^[a-z0-9][a-z0-9-]{1,61}[a-z0-9]$'", name=op.f('ck_tenants_slug_format')),
    sa.PrimaryKeyConstraint('id', name=op.f('pk_tenants')),
    sa.UniqueConstraint('slug', name=op.f('uq_tenants_slug'))
    )
    op.create_table('users',
    sa.Column('email', sa.String(length=320), nullable=False),
    sa.Column('full_name', sa.String(length=200), nullable=True),
    sa.Column('is_active', sa.Boolean(), server_default=sa.text('true'), nullable=False),
    sa.Column('id', sa.Uuid(), server_default=sa.text('gen_random_uuid()'), nullable=False),
    sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.Column('updated_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.CheckConstraint('email = lower(email)', name=op.f('ck_users_email_lowercase')),
    sa.PrimaryKeyConstraint('id', name=op.f('pk_users')),
    sa.UniqueConstraint('email', name=op.f('uq_users_email'))
    )
    op.create_table('api_keys',
    sa.Column('name', sa.String(length=100), nullable=False),
    sa.Column('key_prefix', sa.String(length=16), nullable=False),
    sa.Column('key_hash', sa.String(length=64), nullable=False),
    sa.Column('scopes', postgresql.ARRAY(sa.Text()), server_default=sa.text("'{}'::text[]"), nullable=False),
    sa.Column('created_by', sa.Uuid(), nullable=True),
    sa.Column('last_used_at', sa.DateTime(timezone=True), nullable=True),
    sa.Column('expires_at', sa.DateTime(timezone=True), nullable=True),
    sa.Column('revoked_at', sa.DateTime(timezone=True), nullable=True),
    sa.Column('id', sa.Uuid(), server_default=sa.text('gen_random_uuid()'), nullable=False),
    sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.Column('updated_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.Column('tenant_id', sa.Uuid(), nullable=False),
    sa.ForeignKeyConstraint(['created_by'], ['users.id'], name=op.f('fk_api_keys_created_by_users'), ondelete='SET NULL'),
    sa.ForeignKeyConstraint(['tenant_id'], ['tenants.id'], name=op.f('fk_api_keys_tenant_id_tenants'), ondelete='CASCADE'),
    sa.PrimaryKeyConstraint('id', name=op.f('pk_api_keys')),
    sa.UniqueConstraint('key_hash', name=op.f('uq_api_keys_key_hash'))
    )
    op.create_index(op.f('ix_api_keys_tenant_id'), 'api_keys', ['tenant_id'], unique=False)
    op.create_table('audit_logs',
    sa.Column('actor_user_id', sa.Uuid(), nullable=True),
    sa.Column('action', sa.String(length=100), nullable=False),
    sa.Column('entity_type', sa.String(length=50), nullable=False),
    sa.Column('entity_id', sa.String(length=64), nullable=True),
    sa.Column('details', postgresql.JSONB(astext_type=sa.Text()), server_default=sa.text("'{}'::jsonb"), nullable=False),
    sa.Column('ip_address', sa.String(length=45), nullable=True),
    sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.Column('id', sa.Uuid(), server_default=sa.text('gen_random_uuid()'), nullable=False),
    sa.Column('tenant_id', sa.Uuid(), nullable=False),
    sa.ForeignKeyConstraint(['actor_user_id'], ['users.id'], name=op.f('fk_audit_logs_actor_user_id_users'), ondelete='SET NULL'),
    sa.ForeignKeyConstraint(['tenant_id'], ['tenants.id'], name=op.f('fk_audit_logs_tenant_id_tenants'), ondelete='CASCADE'),
    sa.PrimaryKeyConstraint('id', name=op.f('pk_audit_logs'))
    )
    op.create_index(op.f('ix_audit_logs_tenant_id'), 'audit_logs', ['tenant_id'], unique=False)
    op.create_index('ix_audit_logs_tenant_id_created_at', 'audit_logs', ['tenant_id', 'created_at'], unique=False)
    op.create_table('connections',
    sa.Column('provider', sa.String(length=50), nullable=False),
    sa.Column('display_name', sa.String(length=200), nullable=False),
    sa.Column('external_account_id', sa.String(length=255), nullable=True),
    sa.Column('status', sa.Enum('pending', 'healthy', 'degraded', 'error', 'revoked', name='connection_status', native_enum=False, create_constraint=True, length=32), server_default='pending', nullable=False),
    sa.Column('credentials_ciphertext', sa.LargeBinary(), nullable=True),
    sa.Column('credentials_key_id', sa.String(length=64), nullable=True),
    sa.Column('scopes', postgresql.ARRAY(sa.Text()), server_default=sa.text("'{}'::text[]"), nullable=False),
    sa.Column('token_expires_at', sa.DateTime(timezone=True), nullable=True),
    sa.Column('webhook_expires_at', sa.DateTime(timezone=True), nullable=True),
    sa.Column('sync_cursor', sa.String(length=255), nullable=True),
    sa.Column('history_imported_at', sa.DateTime(timezone=True), nullable=True),
    sa.Column('last_health_check_at', sa.DateTime(timezone=True), nullable=True),
    sa.Column('last_error', sa.Text(), nullable=True),
    sa.Column('created_by', sa.Uuid(), nullable=True),
    sa.Column('id', sa.Uuid(), server_default=sa.text('gen_random_uuid()'), nullable=False),
    sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.Column('updated_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.Column('tenant_id', sa.Uuid(), nullable=False),
    sa.ForeignKeyConstraint(['created_by'], ['users.id'], name=op.f('fk_connections_created_by_users'), ondelete='SET NULL'),
    sa.ForeignKeyConstraint(['tenant_id'], ['tenants.id'], name=op.f('fk_connections_tenant_id_tenants'), ondelete='CASCADE'),
    sa.PrimaryKeyConstraint('id', name=op.f('pk_connections')),
    sa.UniqueConstraint('tenant_id', 'id', name=op.f('uq_connections_tenant_id_id')),
    sa.UniqueConstraint('tenant_id', 'provider', 'external_account_id', name=op.f('uq_connections_tenant_id_provider_external_account_id'))
    )
    op.create_index(op.f('ix_connections_tenant_id'), 'connections', ['tenant_id'], unique=False)
    op.create_table('memberships',
    sa.Column('user_id', sa.Uuid(), nullable=False),
    sa.Column('role', sa.Enum('owner', 'admin', 'builder', 'reviewer', 'viewer', name='role', native_enum=False, create_constraint=True, length=32), nullable=False),
    sa.Column('id', sa.Uuid(), server_default=sa.text('gen_random_uuid()'), nullable=False),
    sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.Column('updated_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.Column('tenant_id', sa.Uuid(), nullable=False),
    sa.ForeignKeyConstraint(['tenant_id'], ['tenants.id'], name=op.f('fk_memberships_tenant_id_tenants'), ondelete='CASCADE'),
    sa.ForeignKeyConstraint(['user_id'], ['users.id'], name=op.f('fk_memberships_user_id_users'), ondelete='CASCADE'),
    sa.PrimaryKeyConstraint('id', name=op.f('pk_memberships')),
    sa.UniqueConstraint('tenant_id', 'user_id', name=op.f('uq_memberships_tenant_id_user_id'))
    )
    op.create_index(op.f('ix_memberships_tenant_id'), 'memberships', ['tenant_id'], unique=False)
    op.create_index(op.f('ix_memberships_user_id'), 'memberships', ['user_id'], unique=False)
    op.create_table('subscriptions',
    sa.Column('plan', sa.Enum('free', 'starter', 'pro', name='subscription_plan', native_enum=False, create_constraint=True, length=32), nullable=False),
    sa.Column('status', sa.Enum('incomplete', 'active', 'past_due', 'canceled', name='subscription_status', native_enum=False, create_constraint=True, length=32), nullable=False),
    sa.Column('stripe_customer_id', sa.String(length=255), nullable=True),
    sa.Column('stripe_subscription_id', sa.String(length=255), nullable=True),
    sa.Column('current_period_start', sa.DateTime(timezone=True), nullable=True),
    sa.Column('current_period_end', sa.DateTime(timezone=True), nullable=True),
    sa.Column('cancel_at_period_end', sa.Boolean(), server_default=sa.text('false'), nullable=False),
    sa.Column('id', sa.Uuid(), server_default=sa.text('gen_random_uuid()'), nullable=False),
    sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.Column('updated_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.Column('tenant_id', sa.Uuid(), nullable=False),
    sa.ForeignKeyConstraint(['tenant_id'], ['tenants.id'], name=op.f('fk_subscriptions_tenant_id_tenants'), ondelete='CASCADE'),
    sa.PrimaryKeyConstraint('id', name=op.f('pk_subscriptions')),
    sa.UniqueConstraint('stripe_subscription_id', name=op.f('uq_subscriptions_stripe_subscription_id'))
    )
    op.create_index(op.f('ix_subscriptions_tenant_id'), 'subscriptions', ['tenant_id'], unique=False)
    op.create_index('uq_subscriptions_tenant_id_live', 'subscriptions', ['tenant_id'], unique=True, postgresql_where=sa.text("status IN ('incomplete', 'active', 'past_due')"))
    op.create_table('workflows',
    sa.Column('name', sa.String(length=200), nullable=False),
    sa.Column('description', sa.Text(), nullable=True),
    sa.Column('created_by', sa.Uuid(), nullable=True),
    sa.Column('archived_at', sa.DateTime(timezone=True), nullable=True),
    sa.Column('id', sa.Uuid(), server_default=sa.text('gen_random_uuid()'), nullable=False),
    sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.Column('updated_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.Column('tenant_id', sa.Uuid(), nullable=False),
    sa.ForeignKeyConstraint(['created_by'], ['users.id'], name=op.f('fk_workflows_created_by_users'), ondelete='SET NULL'),
    sa.ForeignKeyConstraint(['tenant_id'], ['tenants.id'], name=op.f('fk_workflows_tenant_id_tenants'), ondelete='CASCADE'),
    sa.PrimaryKeyConstraint('id', name=op.f('pk_workflows')),
    sa.UniqueConstraint('tenant_id', 'id', name=op.f('uq_workflows_tenant_id_id')),
    sa.UniqueConstraint('tenant_id', 'name', name=op.f('uq_workflows_tenant_id_name'))
    )
    op.create_index(op.f('ix_workflows_tenant_id'), 'workflows', ['tenant_id'], unique=False)
    op.create_table('documents',
    sa.Column('connection_id', sa.Uuid(), nullable=True),
    sa.Column('source', sa.Enum('upload', 'connector', name='document_source', native_enum=False, create_constraint=True, length=32), nullable=False),
    sa.Column('external_id', sa.String(length=255), nullable=True),
    sa.Column('title', sa.String(length=500), nullable=False),
    sa.Column('source_url', sa.Text(), nullable=True),
    sa.Column('mime_type', sa.String(length=127), nullable=True),
    sa.Column('size_bytes', sa.BigInteger(), nullable=True),
    sa.Column('storage_path', sa.String(length=500), nullable=True),
    sa.Column('content_hash', sa.String(length=64), nullable=True),
    sa.Column('status', sa.Enum('pending', 'processing', 'ready', 'failed', name='document_status', native_enum=False, create_constraint=True, length=32), server_default='pending', nullable=False),
    sa.Column('error', sa.Text(), nullable=True),
    sa.Column('source_updated_at', sa.DateTime(timezone=True), nullable=True),
    sa.Column('indexed_at', sa.DateTime(timezone=True), nullable=True),
    sa.Column('uploaded_by', sa.Uuid(), nullable=True),
    sa.Column('id', sa.Uuid(), server_default=sa.text('gen_random_uuid()'), nullable=False),
    sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.Column('updated_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.Column('tenant_id', sa.Uuid(), nullable=False),
    sa.CheckConstraint('size_bytes IS NULL OR size_bytes >= 0', name=op.f('ck_documents_size_non_negative')),
    sa.ForeignKeyConstraint(['tenant_id', 'connection_id'], ['connections.tenant_id', 'connections.id'], name=op.f('fk_documents_tenant_id_connection_id_connections')),
    sa.ForeignKeyConstraint(['tenant_id'], ['tenants.id'], name=op.f('fk_documents_tenant_id_tenants'), ondelete='CASCADE'),
    sa.ForeignKeyConstraint(['uploaded_by'], ['users.id'], name=op.f('fk_documents_uploaded_by_users'), ondelete='SET NULL'),
    sa.PrimaryKeyConstraint('id', name=op.f('pk_documents')),
    sa.UniqueConstraint('tenant_id', 'connection_id', 'external_id', name=op.f('uq_documents_tenant_id_connection_id_external_id')),
    sa.UniqueConstraint('tenant_id', 'id', name=op.f('uq_documents_tenant_id_id'))
    )
    op.create_index(op.f('ix_documents_tenant_id'), 'documents', ['tenant_id'], unique=False)
    op.create_index('ix_documents_tenant_id_status', 'documents', ['tenant_id', 'status'], unique=False)
    op.create_table('eval_sets',
    sa.Column('workflow_id', sa.Uuid(), nullable=True),
    sa.Column('name', sa.String(length=200), nullable=False),
    sa.Column('job_type', sa.String(length=50), nullable=False),
    sa.Column('cases', postgresql.JSONB(astext_type=sa.Text()), server_default=sa.text("'[]'::jsonb"), nullable=False),
    sa.Column('case_count', sa.Integer(), server_default=sa.text('0'), nullable=False),
    sa.Column('pass_threshold', sa.Numeric(precision=5, scale=4), server_default=sa.text('0.8000'), nullable=False),
    sa.Column('id', sa.Uuid(), server_default=sa.text('gen_random_uuid()'), nullable=False),
    sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.Column('updated_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.Column('tenant_id', sa.Uuid(), nullable=False),
    sa.CheckConstraint('case_count >= 0', name=op.f('ck_eval_sets_case_count_non_negative')),
    sa.CheckConstraint('pass_threshold >= 0 AND pass_threshold <= 1', name=op.f('ck_eval_sets_threshold_range')),
    sa.ForeignKeyConstraint(['tenant_id', 'workflow_id'], ['workflows.tenant_id', 'workflows.id'], name=op.f('fk_eval_sets_tenant_id_workflow_id_workflows')),
    sa.ForeignKeyConstraint(['tenant_id'], ['tenants.id'], name=op.f('fk_eval_sets_tenant_id_tenants'), ondelete='CASCADE'),
    sa.PrimaryKeyConstraint('id', name=op.f('pk_eval_sets')),
    sa.UniqueConstraint('tenant_id', 'id', name=op.f('uq_eval_sets_tenant_id_id')),
    sa.UniqueConstraint('tenant_id', 'name', name=op.f('uq_eval_sets_tenant_id_name'))
    )
    op.create_index(op.f('ix_eval_sets_tenant_id'), 'eval_sets', ['tenant_id'], unique=False)
    op.create_table('events',
    sa.Column('connection_id', sa.Uuid(), nullable=False),
    sa.Column('dedup_key', sa.String(length=255), nullable=False),
    sa.Column('event_type', sa.String(length=100), nullable=False),
    sa.Column('payload', postgresql.JSONB(astext_type=sa.Text()), server_default=sa.text("'{}'::jsonb"), nullable=False),
    sa.Column('status', sa.Enum('received', 'processed', 'ignored', 'failed', name='event_status', native_enum=False, create_constraint=True, length=32), server_default='received', nullable=False),
    sa.Column('processed_at', sa.DateTime(timezone=True), nullable=True),
    sa.Column('error', sa.Text(), nullable=True),
    sa.Column('id', sa.Uuid(), server_default=sa.text('gen_random_uuid()'), nullable=False),
    sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.Column('updated_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.Column('tenant_id', sa.Uuid(), nullable=False),
    sa.ForeignKeyConstraint(['tenant_id', 'connection_id'], ['connections.tenant_id', 'connections.id'], name=op.f('fk_events_tenant_id_connection_id_connections')),
    sa.ForeignKeyConstraint(['tenant_id'], ['tenants.id'], name=op.f('fk_events_tenant_id_tenants'), ondelete='CASCADE'),
    sa.PrimaryKeyConstraint('id', name=op.f('pk_events')),
    sa.UniqueConstraint('tenant_id', 'connection_id', 'dedup_key', name=op.f('uq_events_tenant_id_connection_id_dedup_key')),
    sa.UniqueConstraint('tenant_id', 'id', name=op.f('uq_events_tenant_id_id'))
    )
    op.create_index(op.f('ix_events_tenant_id'), 'events', ['tenant_id'], unique=False)
    op.create_index('ix_events_tenant_id_status_created_at', 'events', ['tenant_id', 'status', 'created_at'], unique=False)
    op.create_table('workflow_versions',
    sa.Column('workflow_id', sa.Uuid(), nullable=False),
    sa.Column('version_number', sa.Integer(), nullable=False),
    sa.Column('definition', postgresql.JSONB(astext_type=sa.Text()), server_default=sa.text("'{}'::jsonb"), nullable=False),
    sa.Column('status', sa.Enum('draft', 'testing', 'gate_passed', 'published', 'archived', name='workflow_version_status', native_enum=False, create_constraint=True, length=32), server_default='draft', nullable=False),
    sa.Column('trigger_connection_id', sa.Uuid(), nullable=True),
    sa.Column('trigger_event_type', sa.String(length=100), nullable=True),
    sa.Column('eval_score', sa.Numeric(precision=5, scale=4), nullable=True),
    sa.Column('change_note', sa.Text(), nullable=True),
    sa.Column('created_by', sa.Uuid(), nullable=True),
    sa.Column('published_by', sa.Uuid(), nullable=True),
    sa.Column('published_at', sa.DateTime(timezone=True), nullable=True),
    sa.Column('id', sa.Uuid(), server_default=sa.text('gen_random_uuid()'), nullable=False),
    sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.Column('updated_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.Column('tenant_id', sa.Uuid(), nullable=False),
    sa.CheckConstraint('eval_score IS NULL OR (eval_score >= 0 AND eval_score <= 1)', name=op.f('ck_workflow_versions_eval_score_range')),
    sa.CheckConstraint('version_number > 0', name=op.f('ck_workflow_versions_version_number_positive')),
    sa.ForeignKeyConstraint(['created_by'], ['users.id'], name=op.f('fk_workflow_versions_created_by_users'), ondelete='SET NULL'),
    sa.ForeignKeyConstraint(['published_by'], ['users.id'], name=op.f('fk_workflow_versions_published_by_users'), ondelete='SET NULL'),
    sa.ForeignKeyConstraint(['tenant_id', 'trigger_connection_id'], ['connections.tenant_id', 'connections.id'], name=op.f('fk_workflow_versions_tenant_id_trigger_connection_id_connections')),
    sa.ForeignKeyConstraint(['tenant_id', 'workflow_id'], ['workflows.tenant_id', 'workflows.id'], name=op.f('fk_workflow_versions_tenant_id_workflow_id_workflows'), ondelete='CASCADE'),
    sa.ForeignKeyConstraint(['tenant_id'], ['tenants.id'], name=op.f('fk_workflow_versions_tenant_id_tenants'), ondelete='CASCADE'),
    sa.PrimaryKeyConstraint('id', name=op.f('pk_workflow_versions')),
    sa.UniqueConstraint('tenant_id', 'id', name=op.f('uq_workflow_versions_tenant_id_id')),
    sa.UniqueConstraint('workflow_id', 'version_number', name=op.f('uq_workflow_versions_workflow_id_version_number'))
    )
    op.create_index(op.f('ix_workflow_versions_tenant_id'), 'workflow_versions', ['tenant_id'], unique=False)
    op.create_index('ix_workflow_versions_trigger', 'workflow_versions', ['tenant_id', 'trigger_connection_id', 'trigger_event_type'], unique=False, postgresql_where=sa.text("status = 'published'"))
    op.create_index('uq_workflow_versions_workflow_id_published', 'workflow_versions', ['workflow_id'], unique=True, postgresql_where=sa.text("status = 'published'"))
    op.create_table('doc_chunks',
    sa.Column('document_id', sa.Uuid(), nullable=False),
    sa.Column('chunk_index', sa.Integer(), nullable=False),
    sa.Column('content', sa.Text(), nullable=False),
    sa.Column('token_count', sa.Integer(), nullable=True),
    sa.Column('metadata', postgresql.JSONB(astext_type=sa.Text()), nullable=True),
    sa.Column('content_tsv', postgresql.TSVECTOR(), sa.Computed("to_tsvector('english', content)", persisted=True), nullable=True),
    sa.Column('embedding', pgvector.sqlalchemy.vector.VECTOR(dim=384), nullable=True),
    sa.Column('embedding_model', sa.String(length=100), nullable=True),
    sa.Column('id', sa.Uuid(), server_default=sa.text('gen_random_uuid()'), nullable=False),
    sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.Column('updated_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.Column('tenant_id', sa.Uuid(), nullable=False),
    sa.CheckConstraint('chunk_index >= 0', name=op.f('ck_doc_chunks_chunk_index_non_negative')),
    sa.ForeignKeyConstraint(['tenant_id', 'document_id'], ['documents.tenant_id', 'documents.id'], name=op.f('fk_doc_chunks_tenant_id_document_id_documents'), ondelete='CASCADE'),
    sa.ForeignKeyConstraint(['tenant_id'], ['tenants.id'], name=op.f('fk_doc_chunks_tenant_id_tenants'), ondelete='CASCADE'),
    sa.PrimaryKeyConstraint('id', name=op.f('pk_doc_chunks')),
    sa.UniqueConstraint('document_id', 'chunk_index', name=op.f('uq_doc_chunks_document_id_chunk_index'))
    )
    op.create_index('ix_doc_chunks_content_tsv', 'doc_chunks', ['content_tsv'], unique=False, postgresql_using='gin')
    op.create_index('ix_doc_chunks_embedding_hnsw', 'doc_chunks', ['embedding'], unique=False, postgresql_using='hnsw', postgresql_ops={'embedding': 'vector_cosine_ops'})
    op.create_index(op.f('ix_doc_chunks_tenant_id'), 'doc_chunks', ['tenant_id'], unique=False)
    op.create_index('ix_doc_chunks_tenant_id_document_id', 'doc_chunks', ['tenant_id', 'document_id'], unique=False)
    op.create_table('eval_results',
    sa.Column('eval_set_id', sa.Uuid(), nullable=False),
    sa.Column('workflow_version_id', sa.Uuid(), nullable=True),
    sa.Column('score', sa.Numeric(precision=5, scale=4), nullable=False),
    sa.Column('passed', sa.Boolean(), nullable=False),
    sa.Column('model', sa.String(length=100), nullable=True),
    sa.Column('cost_usd', sa.Numeric(precision=12, scale=6), server_default=sa.text('0'), nullable=False),
    sa.Column('case_results', postgresql.JSONB(astext_type=sa.Text()), server_default=sa.text("'[]'::jsonb"), nullable=False),
    sa.Column('id', sa.Uuid(), server_default=sa.text('gen_random_uuid()'), nullable=False),
    sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.Column('updated_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.Column('tenant_id', sa.Uuid(), nullable=False),
    sa.CheckConstraint('cost_usd >= 0', name=op.f('ck_eval_results_cost_non_negative')),
    sa.CheckConstraint('score >= 0 AND score <= 1', name=op.f('ck_eval_results_score_range')),
    sa.ForeignKeyConstraint(['tenant_id', 'eval_set_id'], ['eval_sets.tenant_id', 'eval_sets.id'], name=op.f('fk_eval_results_tenant_id_eval_set_id_eval_sets'), ondelete='CASCADE'),
    sa.ForeignKeyConstraint(['tenant_id', 'workflow_version_id'], ['workflow_versions.tenant_id', 'workflow_versions.id'], name=op.f('fk_eval_results_tenant_id_workflow_version_id_workflow_versions')),
    sa.ForeignKeyConstraint(['tenant_id'], ['tenants.id'], name=op.f('fk_eval_results_tenant_id_tenants'), ondelete='CASCADE'),
    sa.PrimaryKeyConstraint('id', name=op.f('pk_eval_results'))
    )
    op.create_index(op.f('ix_eval_results_tenant_id'), 'eval_results', ['tenant_id'], unique=False)
    op.create_index('ix_eval_results_tenant_id_eval_set_id_created_at', 'eval_results', ['tenant_id', 'eval_set_id', 'created_at'], unique=False)
    op.create_table('runs',
    sa.Column('workflow_version_id', sa.Uuid(), nullable=False),
    sa.Column('event_id', sa.Uuid(), nullable=True),
    sa.Column('trigger_source', sa.Enum('event', 'api', 'schedule', 'manual', name='trigger_source', native_enum=False, create_constraint=True, length=32), nullable=False),
    sa.Column('status', sa.Enum('queued', 'running', 'waiting_timer', 'waiting_human', 'retrying', 'completed', 'failed', 'cancelled', name='run_status', native_enum=False, create_constraint=True, length=32), server_default='queued', nullable=False),
    sa.Column('trace_id', sa.String(length=32), nullable=False),
    sa.Column('idempotency_key', sa.String(length=255), nullable=True),
    sa.Column('worker_task_id', sa.String(length=64), nullable=True),
    sa.Column('input', postgresql.JSONB(astext_type=sa.Text()), server_default=sa.text("'{}'::jsonb"), nullable=False),
    sa.Column('output', postgresql.JSONB(astext_type=sa.Text()), nullable=True),
    sa.Column('error', sa.Text(), nullable=True),
    sa.Column('cost_usd', sa.Numeric(precision=12, scale=6), server_default=sa.text('0'), nullable=False),
    sa.Column('total_tokens', sa.Integer(), server_default=sa.text('0'), nullable=False),
    sa.Column('score', sa.Numeric(precision=5, scale=4), nullable=True),
    sa.Column('started_at', sa.DateTime(timezone=True), nullable=True),
    sa.Column('finished_at', sa.DateTime(timezone=True), nullable=True),
    sa.Column('id', sa.Uuid(), server_default=sa.text('gen_random_uuid()'), nullable=False),
    sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.Column('updated_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.Column('tenant_id', sa.Uuid(), nullable=False),
    sa.CheckConstraint('cost_usd >= 0', name=op.f('ck_runs_cost_non_negative')),
    sa.ForeignKeyConstraint(['tenant_id', 'event_id'], ['events.tenant_id', 'events.id'], name=op.f('fk_runs_tenant_id_event_id_events')),
    sa.ForeignKeyConstraint(['tenant_id', 'workflow_version_id'], ['workflow_versions.tenant_id', 'workflow_versions.id'], name=op.f('fk_runs_tenant_id_workflow_version_id_workflow_versions')),
    sa.ForeignKeyConstraint(['tenant_id'], ['tenants.id'], name=op.f('fk_runs_tenant_id_tenants'), ondelete='CASCADE'),
    sa.PrimaryKeyConstraint('id', name=op.f('pk_runs')),
    sa.UniqueConstraint('tenant_id', 'id', name=op.f('uq_runs_tenant_id_id')),
    sa.UniqueConstraint('tenant_id', 'idempotency_key', name=op.f('uq_runs_tenant_id_idempotency_key')),
    sa.UniqueConstraint('trace_id', name=op.f('uq_runs_trace_id'))
    )
    op.create_index('ix_runs_active', 'runs', ['tenant_id', 'status'], unique=False, postgresql_where=sa.text("status IN ('queued', 'running', 'waiting_timer', 'waiting_human', 'retrying')"))
    op.create_index(op.f('ix_runs_tenant_id'), 'runs', ['tenant_id'], unique=False)
    op.create_index('ix_runs_tenant_id_created_at', 'runs', ['tenant_id', 'created_at'], unique=False)
    op.create_index('ix_runs_tenant_id_workflow_version_id', 'runs', ['tenant_id', 'workflow_version_id'], unique=False)
    op.create_table('run_steps',
    sa.Column('run_id', sa.Uuid(), nullable=False),
    sa.Column('step_index', sa.Integer(), nullable=False),
    sa.Column('attempt', sa.Integer(), server_default=sa.text('1'), nullable=False),
    sa.Column('node_id', sa.String(length=100), nullable=False),
    sa.Column('step_type', sa.String(length=50), nullable=False),
    sa.Column('status', sa.Enum('running', 'completed', 'failed', 'skipped', name='run_step_status', native_enum=False, create_constraint=True, length=32), server_default='running', nullable=False),
    sa.Column('input', postgresql.JSONB(astext_type=sa.Text()), server_default=sa.text("'{}'::jsonb"), nullable=False),
    sa.Column('output', postgresql.JSONB(astext_type=sa.Text()), nullable=True),
    sa.Column('model', sa.String(length=100), nullable=True),
    sa.Column('confidence', sa.Numeric(precision=5, scale=4), nullable=True),
    sa.Column('prompt_tokens', sa.Integer(), server_default=sa.text('0'), nullable=False),
    sa.Column('completion_tokens', sa.Integer(), server_default=sa.text('0'), nullable=False),
    sa.Column('cost_usd', sa.Numeric(precision=12, scale=6), server_default=sa.text('0'), nullable=False),
    sa.Column('latency_ms', sa.Integer(), nullable=True),
    sa.Column('error', sa.Text(), nullable=True),
    sa.Column('started_at', sa.DateTime(timezone=True), nullable=True),
    sa.Column('finished_at', sa.DateTime(timezone=True), nullable=True),
    sa.Column('id', sa.Uuid(), server_default=sa.text('gen_random_uuid()'), nullable=False),
    sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.Column('updated_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.Column('tenant_id', sa.Uuid(), nullable=False),
    sa.CheckConstraint('attempt >= 1', name=op.f('ck_run_steps_attempt_positive')),
    sa.CheckConstraint('confidence IS NULL OR (confidence >= 0 AND confidence <= 1)', name=op.f('ck_run_steps_confidence_range')),
    sa.ForeignKeyConstraint(['tenant_id', 'run_id'], ['runs.tenant_id', 'runs.id'], name=op.f('fk_run_steps_tenant_id_run_id_runs'), ondelete='CASCADE'),
    sa.ForeignKeyConstraint(['tenant_id'], ['tenants.id'], name=op.f('fk_run_steps_tenant_id_tenants'), ondelete='CASCADE'),
    sa.PrimaryKeyConstraint('id', name=op.f('pk_run_steps')),
    sa.UniqueConstraint('run_id', 'step_index', 'attempt', name=op.f('uq_run_steps_run_id_step_index_attempt')),
    sa.UniqueConstraint('tenant_id', 'id', name=op.f('uq_run_steps_tenant_id_id'))
    )
    op.create_index(op.f('ix_run_steps_tenant_id'), 'run_steps', ['tenant_id'], unique=False)
    op.create_index('ix_run_steps_tenant_id_run_id', 'run_steps', ['tenant_id', 'run_id'], unique=False)
    op.create_table('usage_records',
    sa.Column('metric', sa.Enum('runs', 'ai_tokens', 'connector_calls', 'storage_bytes', name='usage_metric', native_enum=False, create_constraint=True, length=32), nullable=False),
    sa.Column('quantity', sa.Numeric(precision=18, scale=4), nullable=False),
    sa.Column('cost_usd', sa.Numeric(precision=12, scale=6), server_default=sa.text('0'), nullable=False),
    sa.Column('source_key', sa.String(length=255), nullable=False),
    sa.Column('run_id', sa.Uuid(), nullable=True),
    sa.Column('workflow_id', sa.Uuid(), nullable=True),
    sa.Column('provider', sa.String(length=50), nullable=True),
    sa.Column('model', sa.String(length=100), nullable=True),
    sa.Column('occurred_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.Column('id', sa.Uuid(), server_default=sa.text('gen_random_uuid()'), nullable=False),
    sa.Column('tenant_id', sa.Uuid(), nullable=False),
    sa.CheckConstraint('cost_usd >= 0', name=op.f('ck_usage_records_cost_non_negative')),
    sa.CheckConstraint('quantity >= 0', name=op.f('ck_usage_records_quantity_non_negative')),
    sa.ForeignKeyConstraint(['tenant_id', 'run_id'], ['runs.tenant_id', 'runs.id'], name=op.f('fk_usage_records_tenant_id_run_id_runs')),
    sa.ForeignKeyConstraint(['tenant_id', 'workflow_id'], ['workflows.tenant_id', 'workflows.id'], name=op.f('fk_usage_records_tenant_id_workflow_id_workflows')),
    sa.ForeignKeyConstraint(['tenant_id'], ['tenants.id'], name=op.f('fk_usage_records_tenant_id_tenants'), ondelete='CASCADE'),
    sa.PrimaryKeyConstraint('id', name=op.f('pk_usage_records')),
    sa.UniqueConstraint('tenant_id', 'source_key', name=op.f('uq_usage_records_tenant_id_source_key'))
    )
    op.create_index(op.f('ix_usage_records_tenant_id'), 'usage_records', ['tenant_id'], unique=False)
    op.create_index('ix_usage_records_tenant_id_metric_occurred_at', 'usage_records', ['tenant_id', 'metric', 'occurred_at'], unique=False)
    op.create_index('ix_usage_records_tenant_id_run_id', 'usage_records', ['tenant_id', 'run_id'], unique=False)
    op.create_table('action_logs',
    sa.Column('run_id', sa.Uuid(), nullable=False),
    sa.Column('run_step_id', sa.Uuid(), nullable=True),
    sa.Column('connection_id', sa.Uuid(), nullable=False),
    sa.Column('action_type', sa.String(length=100), nullable=False),
    sa.Column('idempotency_key', sa.String(length=255), nullable=False),
    sa.Column('status', sa.Enum('pending', 'succeeded', 'failed', 'unknown', name='action_status', native_enum=False, create_constraint=True, length=32), server_default='pending', nullable=False),
    sa.Column('request', postgresql.JSONB(astext_type=sa.Text()), server_default=sa.text("'{}'::jsonb"), nullable=False),
    sa.Column('response', postgresql.JSONB(astext_type=sa.Text()), nullable=True),
    sa.Column('external_ref', sa.String(length=255), nullable=True),
    sa.Column('attempts', sa.Integer(), server_default=sa.text('0'), nullable=False),
    sa.Column('error', sa.Text(), nullable=True),
    sa.Column('executed_at', sa.DateTime(timezone=True), nullable=True),
    sa.Column('id', sa.Uuid(), server_default=sa.text('gen_random_uuid()'), nullable=False),
    sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.Column('updated_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.Column('tenant_id', sa.Uuid(), nullable=False),
    sa.CheckConstraint('attempts >= 0', name=op.f('ck_action_logs_attempts_non_negative')),
    sa.ForeignKeyConstraint(['tenant_id', 'connection_id'], ['connections.tenant_id', 'connections.id'], name=op.f('fk_action_logs_tenant_id_connection_id_connections')),
    sa.ForeignKeyConstraint(['tenant_id', 'run_id'], ['runs.tenant_id', 'runs.id'], name=op.f('fk_action_logs_tenant_id_run_id_runs'), ondelete='CASCADE'),
    sa.ForeignKeyConstraint(['tenant_id', 'run_step_id'], ['run_steps.tenant_id', 'run_steps.id'], name=op.f('fk_action_logs_tenant_id_run_step_id_run_steps')),
    sa.ForeignKeyConstraint(['tenant_id'], ['tenants.id'], name=op.f('fk_action_logs_tenant_id_tenants'), ondelete='CASCADE'),
    sa.PrimaryKeyConstraint('id', name=op.f('pk_action_logs')),
    sa.UniqueConstraint('tenant_id', 'idempotency_key', name=op.f('uq_action_logs_tenant_id_idempotency_key'))
    )
    op.create_index(op.f('ix_action_logs_tenant_id'), 'action_logs', ['tenant_id'], unique=False)
    op.create_index('ix_action_logs_tenant_id_run_id', 'action_logs', ['tenant_id', 'run_id'], unique=False)
    op.create_index('ix_action_logs_unresolved', 'action_logs', ['tenant_id', 'status'], unique=False, postgresql_where=sa.text("status IN ('pending', 'unknown')"))
    op.create_table('guardrail_events',
    sa.Column('run_id', sa.Uuid(), nullable=True),
    sa.Column('run_step_id', sa.Uuid(), nullable=True),
    sa.Column('layer', sa.String(length=30), nullable=False),
    sa.Column('rule_id', sa.String(length=100), nullable=False),
    sa.Column('decision', sa.Enum('blocked', 'masked', 'escalated', name='guardrail_decision', native_enum=False, create_constraint=True, length=32), nullable=False),
    sa.Column('reason', sa.Text(), nullable=False),
    sa.Column('excerpt_redacted', sa.Text(), nullable=True),
    sa.Column('details', postgresql.JSONB(astext_type=sa.Text()), server_default=sa.text("'{}'::jsonb"), nullable=False),
    sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.Column('id', sa.Uuid(), server_default=sa.text('gen_random_uuid()'), nullable=False),
    sa.Column('tenant_id', sa.Uuid(), nullable=False),
    sa.ForeignKeyConstraint(['tenant_id', 'run_id'], ['runs.tenant_id', 'runs.id'], name=op.f('fk_guardrail_events_tenant_id_run_id_runs')),
    sa.ForeignKeyConstraint(['tenant_id', 'run_step_id'], ['run_steps.tenant_id', 'run_steps.id'], name=op.f('fk_guardrail_events_tenant_id_run_step_id_run_steps')),
    sa.ForeignKeyConstraint(['tenant_id'], ['tenants.id'], name=op.f('fk_guardrail_events_tenant_id_tenants'), ondelete='CASCADE'),
    sa.PrimaryKeyConstraint('id', name=op.f('pk_guardrail_events'))
    )
    op.create_index(op.f('ix_guardrail_events_tenant_id'), 'guardrail_events', ['tenant_id'], unique=False)
    op.create_index('ix_guardrail_events_tenant_id_created_at', 'guardrail_events', ['tenant_id', 'created_at'], unique=False)
    op.create_index('ix_guardrail_events_tenant_id_run_id', 'guardrail_events', ['tenant_id', 'run_id'], unique=False)
    op.create_table('review_tasks',
    sa.Column('run_id', sa.Uuid(), nullable=False),
    sa.Column('run_step_id', sa.Uuid(), nullable=False),
    sa.Column('status', sa.Enum('open', 'escalated', 'claimed', 'approved', 'edited', 'rejected', name='review_task_status', native_enum=False, create_constraint=True, length=32), server_default='open', nullable=False),
    sa.Column('risk_reason', sa.String(length=100), nullable=False),
    sa.Column('proposal', postgresql.JSONB(astext_type=sa.Text()), server_default=sa.text("'{}'::jsonb"), nullable=False),
    sa.Column('evidence', postgresql.JSONB(astext_type=sa.Text()), server_default=sa.text("'{}'::jsonb"), nullable=False),
    sa.Column('confidence', sa.Numeric(precision=5, scale=4), nullable=True),
    sa.Column('deadline_at', sa.DateTime(timezone=True), nullable=False),
    sa.Column('escalated_at', sa.DateTime(timezone=True), nullable=True),
    sa.Column('claimed_by', sa.Uuid(), nullable=True),
    sa.Column('claimed_at', sa.DateTime(timezone=True), nullable=True),
    sa.Column('claim_expires_at', sa.DateTime(timezone=True), nullable=True),
    sa.Column('decided_by', sa.Uuid(), nullable=True),
    sa.Column('decided_at', sa.DateTime(timezone=True), nullable=True),
    sa.Column('decision_reason', sa.Text(), nullable=True),
    sa.Column('correction', postgresql.JSONB(astext_type=sa.Text()), nullable=True),
    sa.Column('id', sa.Uuid(), server_default=sa.text('gen_random_uuid()'), nullable=False),
    sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.Column('updated_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.Column('tenant_id', sa.Uuid(), nullable=False),
    sa.ForeignKeyConstraint(['claimed_by'], ['users.id'], name=op.f('fk_review_tasks_claimed_by_users'), ondelete='SET NULL'),
    sa.ForeignKeyConstraint(['decided_by'], ['users.id'], name=op.f('fk_review_tasks_decided_by_users'), ondelete='SET NULL'),
    sa.ForeignKeyConstraint(['tenant_id', 'run_id'], ['runs.tenant_id', 'runs.id'], name=op.f('fk_review_tasks_tenant_id_run_id_runs'), ondelete='CASCADE'),
    sa.ForeignKeyConstraint(['tenant_id', 'run_step_id'], ['run_steps.tenant_id', 'run_steps.id'], name=op.f('fk_review_tasks_tenant_id_run_step_id_run_steps')),
    sa.ForeignKeyConstraint(['tenant_id'], ['tenants.id'], name=op.f('fk_review_tasks_tenant_id_tenants'), ondelete='CASCADE'),
    sa.PrimaryKeyConstraint('id', name=op.f('pk_review_tasks'))
    )
    op.create_index('ix_review_tasks_inbox', 'review_tasks', ['tenant_id', 'status', 'deadline_at'], unique=False)
    op.create_index(op.f('ix_review_tasks_tenant_id'), 'review_tasks', ['tenant_id'], unique=False)
    op.create_index('ix_review_tasks_tenant_id_run_id', 'review_tasks', ['tenant_id', 'run_id'], unique=False)
    op.create_index('uq_review_tasks_tenant_id_run_step_id_open', 'review_tasks', ['tenant_id', 'run_step_id'], unique=True, postgresql_where=sa.text("status IN ('open', 'escalated', 'claimed')"))

    _apply_rls()


def downgrade() -> None:
    op.drop_index('uq_review_tasks_tenant_id_run_step_id_open', table_name='review_tasks', postgresql_where=sa.text("status IN ('open', 'escalated', 'claimed')"))
    op.drop_index('ix_review_tasks_tenant_id_run_id', table_name='review_tasks')
    op.drop_index(op.f('ix_review_tasks_tenant_id'), table_name='review_tasks')
    op.drop_index('ix_review_tasks_inbox', table_name='review_tasks')
    op.drop_table('review_tasks')
    op.drop_index('ix_guardrail_events_tenant_id_run_id', table_name='guardrail_events')
    op.drop_index('ix_guardrail_events_tenant_id_created_at', table_name='guardrail_events')
    op.drop_index(op.f('ix_guardrail_events_tenant_id'), table_name='guardrail_events')
    op.drop_table('guardrail_events')
    op.drop_index('ix_action_logs_unresolved', table_name='action_logs', postgresql_where=sa.text("status IN ('pending', 'unknown')"))
    op.drop_index('ix_action_logs_tenant_id_run_id', table_name='action_logs')
    op.drop_index(op.f('ix_action_logs_tenant_id'), table_name='action_logs')
    op.drop_table('action_logs')
    op.drop_index('ix_usage_records_tenant_id_run_id', table_name='usage_records')
    op.drop_index('ix_usage_records_tenant_id_metric_occurred_at', table_name='usage_records')
    op.drop_index(op.f('ix_usage_records_tenant_id'), table_name='usage_records')
    op.drop_table('usage_records')
    op.drop_index('ix_run_steps_tenant_id_run_id', table_name='run_steps')
    op.drop_index(op.f('ix_run_steps_tenant_id'), table_name='run_steps')
    op.drop_table('run_steps')
    op.drop_index('ix_runs_tenant_id_workflow_version_id', table_name='runs')
    op.drop_index('ix_runs_tenant_id_created_at', table_name='runs')
    op.drop_index(op.f('ix_runs_tenant_id'), table_name='runs')
    op.drop_index('ix_runs_active', table_name='runs', postgresql_where=sa.text("status IN ('queued', 'running', 'waiting_timer', 'waiting_human', 'retrying')"))
    op.drop_table('runs')
    op.drop_index('ix_eval_results_tenant_id_eval_set_id_created_at', table_name='eval_results')
    op.drop_index(op.f('ix_eval_results_tenant_id'), table_name='eval_results')
    op.drop_table('eval_results')
    op.drop_index('ix_doc_chunks_tenant_id_document_id', table_name='doc_chunks')
    op.drop_index(op.f('ix_doc_chunks_tenant_id'), table_name='doc_chunks')
    op.drop_index('ix_doc_chunks_embedding_hnsw', table_name='doc_chunks', postgresql_using='hnsw', postgresql_ops={'embedding': 'vector_cosine_ops'})
    op.drop_index('ix_doc_chunks_content_tsv', table_name='doc_chunks', postgresql_using='gin')
    op.drop_table('doc_chunks')
    op.drop_index('uq_workflow_versions_workflow_id_published', table_name='workflow_versions', postgresql_where=sa.text("status = 'published'"))
    op.drop_index('ix_workflow_versions_trigger', table_name='workflow_versions', postgresql_where=sa.text("status = 'published'"))
    op.drop_index(op.f('ix_workflow_versions_tenant_id'), table_name='workflow_versions')
    op.drop_table('workflow_versions')
    op.drop_index('ix_events_tenant_id_status_created_at', table_name='events')
    op.drop_index(op.f('ix_events_tenant_id'), table_name='events')
    op.drop_table('events')
    op.drop_index(op.f('ix_eval_sets_tenant_id'), table_name='eval_sets')
    op.drop_table('eval_sets')
    op.drop_index('ix_documents_tenant_id_status', table_name='documents')
    op.drop_index(op.f('ix_documents_tenant_id'), table_name='documents')
    op.drop_table('documents')
    op.drop_index(op.f('ix_workflows_tenant_id'), table_name='workflows')
    op.drop_table('workflows')
    op.drop_index('uq_subscriptions_tenant_id_live', table_name='subscriptions', postgresql_where=sa.text("status IN ('incomplete', 'active', 'past_due')"))
    op.drop_index(op.f('ix_subscriptions_tenant_id'), table_name='subscriptions')
    op.drop_table('subscriptions')
    op.drop_index(op.f('ix_memberships_user_id'), table_name='memberships')
    op.drop_index(op.f('ix_memberships_tenant_id'), table_name='memberships')
    op.drop_table('memberships')
    op.drop_index(op.f('ix_connections_tenant_id'), table_name='connections')
    op.drop_table('connections')
    op.drop_index('ix_audit_logs_tenant_id_created_at', table_name='audit_logs')
    op.drop_index(op.f('ix_audit_logs_tenant_id'), table_name='audit_logs')
    op.drop_table('audit_logs')
    op.drop_index(op.f('ix_api_keys_tenant_id'), table_name='api_keys')
    op.drop_table('api_keys')
    op.drop_table('users')
    op.drop_table('tenants')

    op.execute("DROP FUNCTION IF EXISTS app_user_id()")
    op.execute("DROP FUNCTION IF EXISTS app_tenant_id()")