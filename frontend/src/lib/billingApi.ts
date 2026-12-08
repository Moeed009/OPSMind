import { api } from './api';

export interface PlanQuota {
  max_active_workflows: number | null;
  max_members: number | null;
  max_monthly_runs: number | null;
  monthly_ai_cost_cap_usd: number;
}

export interface UsageSummary {
  active_workflows: number;
  members: number;
  active_members: number;
  pending_invitations: number;
  monthly_runs: number;
  monthly_ai_spend_usd: number;
}

export interface BillingStatus {
  plan: 'free' | 'starter' | 'pro';
  plan_display_name: string;
  status: string;
  stripe_mode: 'test' | 'live' | 'unconfigured';
  stripe_configured: boolean;
  has_stripe_customer: boolean;
  current_period_end: string | null;
  cancel_at_period_end: boolean;
  monthly_ai_cost_cap_usd: number;
  limits: PlanQuota;
  usage: UsageSummary;
}

export function getBillingStatus(): Promise<BillingStatus> {
  return api<BillingStatus>('/billing/status');
}

export function createCheckoutSession(
  plan: 'starter' | 'pro' | 'advance',
): Promise<{ checkout_url: string; session_id: string }> {
  return api<{ checkout_url: string; session_id: string }>('/billing/checkout-session', {
    method: 'POST',
    body: { plan },
  });
}

export function verifyCheckoutSession(sessionId: string): Promise<BillingStatus> {
  return api<BillingStatus>('/billing/verify-session', {
    method: 'POST',
    body: { session_id: sessionId },
  });
}

export function createPortalSession(): Promise<{ portal_url: string }> {
  return api<{ portal_url: string }>('/billing/portal-session', {
    method: 'POST',
  });
}
