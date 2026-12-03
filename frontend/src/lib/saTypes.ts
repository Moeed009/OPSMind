// Mirrors backend/app/schemas/superadmin.py and backend/app/api/superadmin/auth.py (explicit whitelists).

export interface SaAdmin {
  id: string;
  email: string;
  full_name: string | null;
  last_login_at: string | null;
  mfa_enabled?: boolean;
  mfa_required?: boolean;
  mfa_enrollment_required?: boolean;
  recovery_codes_remaining?: number;
}

export interface SaSession {
  admin: SaAdmin | null;
  expires_in: number;
  mfa_required?: boolean;
  mfa_enrollment_required?: boolean;
}

export interface MfaSetupOut {
  otpauth_uri: string;
  manual_key: string;
  issuer: string;
  account: string;
}

export interface MfaConfirmOut {
  admin: SaAdmin;
  expires_in: number;
  recovery_codes: string[];
}

export interface MfaRecoveryCodesOut {
  recovery_codes: string[];
  recovery_codes_remaining: number;
}

export interface SuperAdminSessionItem {
  sid: string;
  ip_address: string | null;
  user_agent: string | null;
  mfa: boolean;
  is_current: boolean;
  is_enrollment_only: boolean;
  is_expired: boolean;
  created_at: string;
  last_seen_at: string | null;
  expires_at: string;
  revoked_at: string | null;
  revoked_reason: string | null;
}

export interface SuperAdminSessionList extends Paginated<SuperAdminSessionItem> {
  other_active_count: number;
}

export interface RevokeAllSessionsOut {
  revoked_count: number;
}

export interface Paginated<T> {
  items: T[];
  total: number;
  page: number;
  page_size: number;
}

export type CompanyStatus = 'active' | 'suspended' | 'soft_deleted';
export type CompanyPlan = 'free' | 'starter' | 'pro';
export type TenantRole = 'owner' | 'admin' | 'builder' | 'reviewer' | 'viewer';

export interface CompanySummary {
  id: string;
  name: string;
  slug: string;
  region: string;
  plan: string;
  status: string;
  created_at: string;
  suspended_at: string | null;
  deleted_at: string | null;
  member_count: number;
  department_count: number;
  workflow_count: number;
}

export interface SubscriptionSummary {
  plan: string;
  status: string;
  current_period_end: string | null;
  cancel_at_period_end: boolean;
  has_stripe_subscription: boolean;
}

export interface CompanyStats {
  members: number;
  departments: number;
  workflows_total: number;
  workflows_published: number;
  workflows_paused: number;
  connections_total: number;
  runs_by_status: Record<string, number>;
  runs_30d_succeeded: number;
  runs_30d_failed: number;
  ai_tokens_month: number;
  ai_cost_usd_month: number;
  storage_bytes: number;
}

export interface CompanyDetail extends CompanySummary {
  suspended_reason: string | null;
  deleted_reason: string | null;
  monthly_ai_cost_cap_usd: number;
  subscription: SubscriptionSummary | null;
  purge_eligible_at: string | null;
  stats: CompanyStats;
}

export interface CompanyMember {
  user_id: string;
  email: string;
  full_name: string | null;
  role: string;
  is_active: boolean;
  joined_at: string;
}

export interface CompanyDepartment {
  id: string;
  name: string;
  code: string;
  department_type: string;
  status: string;
  member_count: number;
  workflow_count: number;
}

export interface LifecycleResult {
  id: string;
  slug: string;
  previous_status: string;
  status: string;
  paused_workflow_versions: number;
}

export interface PurgeResult {
  tenant_id: string;
  slug: string;
  rows_deleted: Record<string, number>;
  storage_objects_deleted: number;
  storage_objects_failed: number;
}

export interface PurgeInput {
  confirm_slug: string;
  confirmation_phrase: string;
  reason: string;
}

export interface UserMembership {
  tenant_id: string;
  tenant_name: string;
  tenant_slug: string;
  role: string;
}

export interface PlatformUser {
  id: string;
  email: string;
  full_name: string | null;
  is_active: boolean;
  created_at: string;
  sessions_revoked_at: string | null;
  memberships: UserMembership[];
}

export type UserAction = 'disable' | 'enable' | 'revoke-sessions';
export type CompanyAction = 'suspend' | 'reactivate' | 'soft-delete' | 'restore';

export interface Overview {
  companies_total: number;
  companies_active: number;
  companies_suspended: number;
  companies_soft_deleted: number;
  users_total: number;
  users_active: number;
  departments_total: number;
  workflows_total: number;
  workflows_published: number;
  runs_succeeded: number;
  runs_failed: number;
  runs_succeeded_30d: number;
  runs_failed_30d: number;
  ai_tokens_month: number;
  ai_cost_usd_month: number;
  storage_bytes: number;
}

export interface RunTrendPoint {
  day: string;
  succeeded: number;
  failed: number;
  other: number;
}

export interface FailedRun {
  run_id: string;
  tenant_id: string;
  tenant_name: string;
  workflow_id: string | null;
  status: string;
  error: string | null;
  finished_at: string | null;
  created_at: string;
}

export interface CompanyRunBreakdown {
  tenant_id: string;
  tenant_name: string;
  total: number;
  succeeded: number;
  failed: number;
}

export interface WorkflowsMonitoring {
  days: number;
  executions_by_status: Record<string, number>;
  trend: RunTrendPoint[];
  recent_failed: FailedRun[];
  by_company: CompanyRunBreakdown[];
}

export interface AiUsageRow {
  key: string;
  label: string;
  calls: number;
  tokens: number;
  cost_usd: number;
}

export interface AiModelRow {
  provider: string;
  model: string;
  calls: number;
  tokens: number;
  cost_usd: number;
}

export interface AiErrorRow {
  provider: string;
  error_code: string;
  count: number;
}

export interface AiProviderErrorRate {
  provider: string;
  total_runs: number;
  failed_runs: number;
  error_rate: number;
}

export interface AiUsage {
  days: number;
  total_tokens: number;
  total_cost_usd: number;
  by_company: AiUsageRow[];
  by_provider: AiUsageRow[];
  by_model: AiModelRow[];
  errors_by_code: AiErrorRow[];
  error_rates: AiProviderErrorRate[];
}

export interface ProviderHealth {
  provider: string;
  total: number;
  status_counts: Record<string, number>;
  failing: number;
  last_health_check_at: string | null;
}

export interface FailingConnection {
  id: string;
  tenant_id: string;
  tenant_name: string;
  department_id: string | null;
  provider: string;
  status: string;
  last_error: string | null;
  last_health_check_at: string | null;
}

export interface Integrations {
  providers: ProviderHealth[];
  failing_connections: FailingConnection[];
}

export interface OpsRun {
  run_id: string;
  tenant_id: string;
  tenant_name: string;
  department_id: string | null;
  workflow_id: string | null;
  workflow_name: string | null;
  status: string;
  trigger_source: string;
  created_at: string;
  started_at: string | null;
  finished_at: string | null;
  cancel_requested_at: string | null;
}

export interface OpsWorkflow {
  workflow_id: string;
  workflow_name: string;
  tenant_id: string;
  tenant_name: string;
  department_id: string | null;
  state: string;
  platform_paused_at: string | null;
}

export interface OpsConnection {
  connection_id: string;
  tenant_id: string;
  tenant_name: string;
  department_id: string | null;
  provider: string;
  status: string;
  last_health_check_at: string | null;
}

export type OpsTarget =
  | { kind: 'runs'; id: string; action: 'cancel' }
  | { kind: 'workflows'; id: string; action: 'pause' | 'resume' }
  | { kind: 'connections'; id: string; action: 'poll' }
  | { kind: 'storage-cleanup'; id: string; action: 'retry' }
  | { kind: 'ai-control'; id: AiMode; action: 'set' };

export type AiMode = 'default' | 'groq_first' | 'gemini_first' | 'groq_only' | 'gemini_only' | 'all_off';

export interface AiControl {
  mode: AiMode;
  reason: string | null;
  updated_at: string;
  default_primary: string;
  default_fallback: string;
  groq_configured: boolean;
  gemini_configured: boolean;
}

export interface StorageJob {
  id: string;
  former_tenant_id: string;
  status: string;
  attempts: number;
  next_attempt_at: string;
  last_error: string | null;
  created_at: string;
}

export interface Probe {
  name: string;
  status: string;
  latency_ms: number | null;
  detail: string | null;
}

export interface SystemHealth {
  status: string;
  checked_at: string;
  probes: Probe[];
}

export interface SecurityLog {
  id: string;
  created_at: string;
  action: string;
  outcome: string;
  actor_email: string | null;
  target_type: string | null;
  target_id: string | null;
  ip_address: string | null;
  details: Record<string, unknown>;
}

export interface PlatformAlert {
  id: string;
  kind: string;
  severity: string;
  status: string;
  tenant_id: string | null;
  tenant_name: string | null;
  details: Record<string, unknown>;
  first_seen_at: string;
  last_seen_at: string;
  resolved_at: string | null;
  acknowledged_at: string | null;
}

export interface AlertSummary {
  critical: number;
  warning: number;
  acknowledged: number;
  critical_kinds: string[];
  infra_checked: boolean;
}
