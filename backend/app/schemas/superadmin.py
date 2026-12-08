from __future__ import annotations

import uuid
from datetime import datetime
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

MAX_PAGE_SIZE = 100


class _Out(BaseModel):
    model_config = ConfigDict(from_attributes=False, extra="forbid")


class Paginated[T](_Out):
    items: list[T]
    total: int
    page: int
    page_size: int


class CompanySummary(_Out):
    id: uuid.UUID
    name: str
    slug: str
    owner_name: str | None = None
    owner_email: str | None = None
    region: str
    plan: str
    status: str
    created_at: datetime
    suspended_at: datetime | None = None
    deleted_at: datetime | None = None
    member_count: int = 0
    department_count: int = 0
    workflow_count: int = 0


class SubscriptionSummary(_Out):
    plan: str
    status: str
    amount_minor: int | None = None
    currency: str | None = None
    billing_interval: str | None = None
    started_at: datetime | None = None
    current_period_start: datetime | None = None
    current_period_end: datetime | None = None
    next_billing_at: datetime | None = None
    ended_at: datetime | None = None
    trial_start: datetime | None = None
    trial_end: datetime | None = None
    cancel_at_period_end: bool = False
    stripe_customer_id: str | None = None
    stripe_subscription_id: str | None = None
    has_stripe_subscription: bool = False


class CompanyConnectionOut(_Out):
    id: uuid.UUID
    provider: str
    display_name: str | None = None
    external_account_id: str | None = None
    department_id: uuid.UUID | None = None
    status: str
    last_health_check_at: datetime | None = None
    last_error: str | None = None


class CompanyStats(_Out):
    members: int = 0
    departments: int = 0
    workflows_total: int = 0
    workflows_published: int = 0
    workflows_paused: int = 0
    connections_total: int = 0
    runs_by_status: dict[str, int] = Field(default_factory=dict)
    runs_30d_succeeded: int = 0
    runs_30d_failed: int = 0
    ai_tokens_month: int = 0
    ai_cost_usd_month: float = 0.0
    storage_bytes: int = 0


class CompanyDetail(CompanySummary):
    suspended_reason: str | None = None
    deleted_reason: str | None = None
    monthly_ai_cost_cap_usd: float = 0.0
    subscription: SubscriptionSummary | None = None
    purge_eligible_at: datetime | None = None
    stats: CompanyStats


class CompanyMemberOut(_Out):
    user_id: uuid.UUID
    email: str
    full_name: str | None = None
    role: str
    is_active: bool
    joined_at: datetime


class CompanyDepartmentOut(_Out):
    id: uuid.UUID
    name: str
    code: str
    department_type: str
    status: str
    member_count: int = 0
    workflow_count: int = 0


class LifecycleRequest(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    reason: str = Field(min_length=3, max_length=500)


class OptionalReasonRequest(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    reason: str | None = Field(default=None, max_length=500)


class LifecycleResult(_Out):
    id: uuid.UUID
    slug: str
    previous_status: str
    status: str
    paused_workflow_versions: int = 0


class PurgeRequest(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    confirm_slug: str = Field(min_length=1, max_length=63)
    confirmation_phrase: str = Field(min_length=1, max_length=100)
    reason: str = Field(min_length=3, max_length=500)


class PurgeResult(_Out):
    tenant_id: uuid.UUID
    slug: str
    rows_deleted: dict[str, int]
    storage_objects_deleted: int = 0
    storage_objects_failed: int = 0


class UserMembershipOut(_Out):
    tenant_id: uuid.UUID
    tenant_name: str
    tenant_slug: str
    role: str


class PlatformUserOut(_Out):
    id: uuid.UUID
    email: str
    full_name: str | None = None
    is_active: bool
    created_at: datetime
    sessions_revoked_at: datetime | None = None
    memberships: list[UserMembershipOut] = Field(default_factory=list)


class UserActionRequest(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    reason: str | None = Field(default=None, max_length=500)


class OverviewOut(_Out):
    companies_total: int
    companies_active: int
    companies_suspended: int
    companies_soft_deleted: int
    users_total: int
    users_active: int
    departments_total: int
    workflows_total: int
    workflows_published: int
    runs_succeeded: int
    runs_failed: int
    runs_succeeded_30d: int
    runs_failed_30d: int
    ai_tokens_month: int
    ai_cost_usd_month: float
    storage_bytes: int


class AiUsageRow(_Out):
    key: str
    label: str
    calls: int
    tokens: int
    cost_usd: float


class AiModelRow(_Out):
    provider: str
    model: str
    calls: int
    tokens: int
    cost_usd: float


class AiErrorRow(_Out):
    provider: str
    error_code: str
    count: int


class AiProviderErrorRate(_Out):
    provider: str
    total_runs: int
    failed_runs: int
    error_rate: float


class AiUsageOut(_Out):
    days: int
    total_tokens: int
    total_cost_usd: float
    by_company: list[AiUsageRow]
    by_provider: list[AiUsageRow]
    by_model: list[AiModelRow]
    errors_by_code: list[AiErrorRow]
    error_rates: list[AiProviderErrorRate]


class ProviderHealthOut(_Out):
    provider: str
    total: int
    status_counts: dict[str, int]
    failing: int
    last_health_check_at: datetime | None = None


class FailingConnectionOut(_Out):
    id: uuid.UUID
    tenant_id: uuid.UUID
    tenant_name: str
    department_id: uuid.UUID | None = None
    provider: str
    status: str
    last_error: str | None = None
    last_health_check_at: datetime | None = None


class IntegrationsOut(_Out):
    providers: list[ProviderHealthOut]
    failing_connections: list[FailingConnectionOut]


class ProbeOut(_Out):
    name: str
    status: str
    latency_ms: int | None = None
    detail: str | None = None


class SystemHealthOut(_Out):
    status: str
    checked_at: datetime
    probes: list[ProbeOut]


class SecurityLogOut(_Out):
    id: uuid.UUID
    created_at: datetime
    action: str
    outcome: str
    actor_email: str | None = None
    target_type: str | None = None
    target_id: str | None = None
    ip_address: str | None = None
    details: dict


class OpsRunOut(_Out):
    run_id: uuid.UUID
    tenant_id: uuid.UUID
    tenant_name: str
    department_id: uuid.UUID | None = None
    workflow_id: uuid.UUID | None = None
    workflow_name: str | None = None
    status: str
    trigger_source: str
    created_at: datetime
    started_at: datetime | None = None
    finished_at: datetime | None = None
    cancel_requested_at: datetime | None = None


class RunCancelOut(_Out):
    run_id: uuid.UUID
    state: str


class OpsWorkflowOut(_Out):
    workflow_id: uuid.UUID
    workflow_name: str
    tenant_id: uuid.UUID
    tenant_name: str
    department_id: uuid.UUID | None = None
    state: str
    platform_paused_at: datetime | None = None


class WorkflowControlOut(_Out):
    workflow_id: uuid.UUID
    state: str
    platform_paused_at: datetime | None = None


class OpsConnectionOut(_Out):
    connection_id: uuid.UUID
    tenant_id: uuid.UUID
    tenant_name: str
    department_id: uuid.UUID | None = None
    provider: str
    status: str
    last_health_check_at: datetime | None = None


class PollQueuedOut(_Out):
    connection_id: uuid.UUID
    state: str = "queued"


class AiControlRequest(LifecycleRequest):
    mode: Literal["default", "groq_first", "gemini_first", "groq_only", "gemini_only", "all_off"]
    confirmation_phrase: str | None = Field(default=None, max_length=50)


class AiControlOut(_Out):
    mode: str
    reason: str | None = None
    updated_at: datetime
    default_primary: str
    default_fallback: str
    groq_configured: bool
    gemini_configured: bool


class AlertOut(_Out):
    id: uuid.UUID
    kind: str
    severity: str
    status: str
    tenant_id: uuid.UUID | None = None
    tenant_name: str | None = None
    details: dict
    first_seen_at: datetime
    last_seen_at: datetime
    resolved_at: datetime | None = None
    acknowledged_at: datetime | None = None


class AlertSummaryOut(_Out):
    critical: int
    warning: int
    acknowledged: int
    critical_kinds: list[str]
    infra_checked: bool


class BillingOverviewOut(_Out):
    stripe_mode: Literal["test", "unconfigured", "live_blocked"]
    test_mode_enforced: bool = True
    total_companies: int
    active_subscriptions: int
    trialing_subscriptions: int
    past_due_subscriptions: int
    canceled_subscriptions: int
    no_subscription_companies: int
    total_subscription_value_minor: int
    currency: str = "usd"


class CompanyBillingRowOut(_Out):
    tenant_id: uuid.UUID
    company_name: str
    company_slug: str
    company_status: str
    owner_email: str | None = None
    subscription: SubscriptionSummary | None = None


class BillingInvoiceOut(_Out):
    id: uuid.UUID
    stripe_invoice_id: str
    stripe_subscription_id: str | None = None
    number: str | None = None
    status: str
    currency: str
    amount_due: int
    amount_paid: int
    amount_refunded: int = 0
    period_start: datetime | None = None
    period_end: datetime | None = None
    invoiced_at: datetime
    paid_at: datetime | None = None
    hosted_invoice_url: str | None = None


class CompanyBillingDetailOut(_Out):
    stripe_mode: Literal["test", "unconfigured", "live_blocked"]
    test_mode_enforced: bool = True
    tenant_id: uuid.UUID
    company_name: str
    company_slug: str
    company_status: str
    owner_name: str | None = None
    owner_email: str | None = None
    current_subscription: SubscriptionSummary | None = None
    subscription_history: list[SubscriptionSummary] = Field(default_factory=list)
    invoices: list[BillingInvoiceOut] = Field(default_factory=list)


class BillingSyncResultOut(_Out):
    tenant_id: uuid.UUID
    subscriptions_synced: int
    invoices_synced: int
    stripe_customer_id: str | None = None
