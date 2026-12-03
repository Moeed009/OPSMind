import { useEffect, useState } from 'react';
import { Link, useSearchParams } from 'react-router-dom';
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import {
  AlertTriangle,
  Bell,
  Check,
  CheckCircle2,
  CreditCard,
  ExternalLink,
  ShieldAlert,
  Sparkles,
  XCircle,
} from 'lucide-react';
import { getErrorMessage } from '../lib/api';
import {
  createCheckoutSession,
  createPortalSession,
  getBillingStatus,
  verifyCheckoutSession,
} from '../lib/billingApi';
import { useActiveTenant } from '../lib/hooks';
import {
  Badge,
  Button,
  Card,
  CardContent,
  CardDescription,
  CardHeader,
  CardTitle,
  PageHeader,
} from '../components/ui';

const NOTIFICATION_ITEMS = [
  {
    id: 'member-invites',
    title: 'Team Member Invitations',
    description: 'Notify when a new member is invited to the organization.',
  },
  {
    id: 'hitl-reviews',
    title: 'Human-in-the-Loop Review Tasks',
    description: 'Notify reviewers when an AI action is placed in the Review Inbox.',
  },
  {
    id: 'workflow-failures',
    title: 'Workflow Execution Failures',
    description: 'Alert admins immediately if an automated workflow step crashes or times out.',
  },
  {
    id: 'connector-expiry',
    title: 'Connector Token Expirations',
    description: 'Alert when a 3rd-party OAuth connection requires re-authentication.',
  },
];

const PLANS: Array<{
  id: 'free' | 'starter' | 'pro';
  name: string;
  price: string;
  description: string;
  features: string[];
}> = [
  {
    id: 'free',
    name: 'Free',
    price: '$0',
    description: 'For trying out OpsMind automation workflows.',
    features: [
      'Up to 3 active workflows',
      'Up to 3 team members',
      '100 monthly workflow runs',
      '$5/month AI cost cap',
    ],
  },
  {
    id: 'starter',
    name: 'Pro',
    price: '$29',
    description: 'For growing teams automating daily operations.',
    features: [
      'Up to 15 active workflows',
      'Up to 15 team members',
      '2,500 monthly workflow runs',
      '$50/month AI cost cap',
    ],
  },
  {
    id: 'pro',
    name: 'Advance',
    price: '$99',
    description: 'For high-volume autonomous department workflows.',
    features: [
      'Unlimited active workflows',
      'Unlimited team members',
      'Unlimited monthly workflow runs',
      '$250/month AI cost cap',
    ],
  },
];

function UsageMeter({
  label,
  used,
  limit,
  formatValue,
}: {
  label: string;
  used: number;
  limit: number | null;
  formatValue?: (v: number) => string;
}) {
  const fmt = formatValue ?? ((v: number) => String(v));
  const pct = limit ? Math.min(100, Math.round((used / limit) * 100)) : 0;
  const nearLimit = limit !== null && pct >= 85;
  return (
    <div className="space-y-1.5 rounded-[var(--radius-md)] border border-[var(--border)] bg-[var(--surface)] p-3">
      <div className="flex items-center justify-between text-xs">
        <span className="font-medium text-[var(--text-muted)]">{label}</span>
        <span className={`font-semibold ${nearLimit ? 'text-amber-400' : 'text-[var(--text)]'}`}>
          {fmt(used)} / {limit === null ? 'Unlimited' : fmt(limit)}
        </span>
      </div>
      <div className="h-1.5 w-full overflow-hidden rounded-full bg-[var(--border)]">
        <div
          className={`h-full rounded-full transition-all ${
            nearLimit ? 'bg-amber-400' : 'bg-[var(--primary)]'
          }`}
          style={{ width: limit === null ? '12%' : `${pct}%` }}
        />
      </div>
    </div>
  );
}

export default function SettingsPage() {
  const { active } = useActiveTenant();
  const queryClient = useQueryClient();
  const [searchParams, setSearchParams] = useSearchParams();
  const [banner, setBanner] = useState<{ kind: 'success' | 'error'; text: string } | null>(null);
  const [upgradingPlan, setUpgradingPlan] = useState<'starter' | 'pro' | null>(null);

  const canManageSettings = active?.role === 'owner' || active?.role === 'admin';
  const isOwner = active?.role === 'owner';

  const billingQuery = useQuery({
    queryKey: ['billing-status', active?.id],
    queryFn: getBillingStatus,
    enabled: Boolean(active?.id && canManageSettings),
  });

  useEffect(() => {
    const billingParam = searchParams.get('billing');
    const sessionId = searchParams.get('session_id');
    if (billingParam === 'success' && sessionId && isOwner) {
      verifyCheckoutSession(sessionId)
        .then((updated) => {
          setBanner({
            kind: 'success',
            text: `Payment verified! Your workspace is now on the ${updated.plan_display_name} plan.`,
          });
          queryClient.invalidateQueries({ queryKey: ['billing-status'] });
          queryClient.invalidateQueries({ queryKey: ['me'] });
          queryClient.invalidateQueries({ queryKey: ['tenant'] });
        })
        .catch((err) => {
          setBanner({ kind: 'error', text: getErrorMessage(err) });
        })
        .finally(() => {
          setSearchParams({}, { replace: true });
        });
    } else if (billingParam === 'canceled') {
      setBanner({ kind: 'error', text: 'Stripe checkout was canceled. No charges were made.' });
      setSearchParams({}, { replace: true });
    }
  }, [searchParams, setSearchParams, isOwner, queryClient]);

  const checkoutMutation = useMutation({
    mutationFn: (plan: 'starter' | 'pro') => createCheckoutSession(plan),
    onMutate: (plan) => {
      setBanner(null);
      setUpgradingPlan(plan);
    },
    onSuccess: (data) => {
      if (data.checkout_url) {
        window.location.href = data.checkout_url;
      }
    },
    onError: (err) => {
      setBanner({ kind: 'error', text: getErrorMessage(err) });
      setUpgradingPlan(null);
    },
  });

  const portalMutation = useMutation({
    mutationFn: createPortalSession,
    onSuccess: (data) => {
      if (data.portal_url) {
        window.location.href = data.portal_url;
      }
    },
    onError: (err) => {
      setBanner({ kind: 'error', text: getErrorMessage(err) });
    },
  });

  if (!canManageSettings) {
    return (
      <div className="mx-auto max-w-xl py-16 text-center space-y-4">
        <div className="mx-auto flex h-12 w-12 items-center justify-center rounded-[var(--radius-xl)] border border-[var(--warning)]/30 bg-[var(--warning-soft)] text-[var(--warning)]">
          <ShieldAlert className="h-6 w-6" />
        </div>
        <h1 className="text-xl font-semibold text-[var(--text)]">Admin Access Required</h1>
        <p className="text-sm text-[var(--text-muted)]">
          Only workspace Owners and Admins can view or modify workspace settings.
        </p>
        <div>
          <Link to="/">
            <Button variant="secondary" size="sm">
              Back to Overview
            </Button>
          </Link>
        </div>
      </div>
    );
  }

  const billing = billingQuery.data;
  const currentPlan = billing?.plan ?? (active?.plan as 'free' | 'starter' | 'pro') ?? 'free';
  const currentPlanLabel = billing?.plan_display_name ?? currentPlan.toUpperCase();
  const billingStatus = billing?.status ?? 'active';
  const stripeMode = billing?.stripe_mode ?? 'unconfigured';

  return (
    <div className="space-y-6">
      <PageHeader
        title="Workspace Settings"
        description={
          active
            ? `Manage billing, plan quotas, and operational alerts for ${active.name}.`
            : 'Manage billing, plan quotas, and operational alerts.'
        }
        actions={
          <Badge variant="primary">
            <Bell className="h-3 w-3" />
            Preferences & Billing
          </Badge>
        }
      />

      {banner && (
        <div
          className={`flex items-center gap-2.5 rounded-[var(--radius-lg)] border px-4 py-3 text-xs font-medium ${
            banner.kind === 'success'
              ? 'border-emerald-500/30 bg-emerald-500/10 text-emerald-300'
              : 'border-rose-500/30 bg-rose-500/10 text-rose-300'
          }`}
        >
          {banner.kind === 'success' ? (
            <CheckCircle2 className="h-4 w-4 shrink-0" />
          ) : (
            <XCircle className="h-4 w-4 shrink-0" />
          )}
          <span>{banner.text}</span>
        </div>
      )}

      {billingStatus === 'past_due' && (
        <div className="flex items-center justify-between gap-3 rounded-[var(--radius-lg)] border border-amber-500/30 bg-amber-500/10 px-4 py-3 text-xs text-amber-200">
          <div className="flex items-center gap-2">
            <AlertTriangle className="h-4 w-4 shrink-0" />
            <span>
              Your last subscription payment failed (past due). Update your payment method to avoid
              downgrade to Free.
            </span>
          </div>
          {isOwner && (
            <Button
              variant="secondary"
              size="sm"
              onClick={() => portalMutation.mutate()}
              disabled={portalMutation.isPending}
            >
              Update Card
            </Button>
          )}
        </div>
      )}

      {billing?.cancel_at_period_end && billing.current_period_end && (
        <div className="flex items-center gap-2 rounded-[var(--radius-lg)] border border-amber-500/30 bg-amber-500/10 px-4 py-3 text-xs text-amber-200">
          <AlertTriangle className="h-4 w-4 shrink-0" />
          <span>
            Subscription is scheduled to cancel on{' '}
            <strong>{new Date(billing.current_period_end).toLocaleDateString()}</strong>. You keep{' '}
            {currentPlanLabel} access until then.
          </span>
        </div>
      )}

      <Card>
        <CardHeader className="flex flex-row flex-wrap items-center justify-between gap-4 border-b border-[var(--border)]">
          <div>
            <CardTitle className="flex flex-wrap items-center gap-2">
              <CreditCard className="h-4 w-4 text-[var(--primary)]" />
              Billing & Subscription
              {stripeMode === 'test' && (
                <span className="rounded-full border border-amber-500/40 bg-amber-500/15 px-2 py-0.5 text-[10px] font-semibold tracking-wide text-amber-300">
                  TEST MODE
                </span>
              )}
              {stripeMode === 'live' && (
                <span className="rounded-full border border-emerald-500/40 bg-emerald-500/15 px-2 py-0.5 text-[10px] font-semibold tracking-wide text-emerald-300">
                  LIVE
                </span>
              )}
              {stripeMode === 'unconfigured' && (
                <span className="rounded-full border border-[var(--border)] bg-[var(--surface)] px-2 py-0.5 text-[10px] font-semibold tracking-wide text-[var(--text-muted)]">
                  NOT CONFIGURED
                </span>
              )}
            </CardTitle>
            <CardDescription className="mt-1">
              Current plan: <span className="font-semibold text-[var(--text)]">{currentPlanLabel}</span>{' '}
              · Status: <span className="capitalize text-[var(--text)]">{billingStatus}</span>
              {billing?.current_period_end
                ? ` · Renews ${new Date(billing.current_period_end).toLocaleDateString()}`
                : ''}
            </CardDescription>
          </div>
          {isOwner && billing?.has_stripe_customer && (
            <Button
              variant="secondary"
              size="sm"
              onClick={() => portalMutation.mutate()}
              disabled={portalMutation.isPending}
            >
              <ExternalLink className="h-3.5 w-3.5" />
              {portalMutation.isPending ? 'Opening…' : 'Manage Billing'}
            </Button>
          )}
        </CardHeader>

        <CardContent className="space-y-5 pt-5">
          {billing && (
            <div className="grid gap-3 sm:grid-cols-2 lg:grid-cols-4">
              <UsageMeter
                label="Active Workflows"
                used={billing.usage.active_workflows}
                limit={billing.limits.max_active_workflows}
              />
              <UsageMeter
                label="Team Members"
                used={billing.usage.members}
                limit={billing.limits.max_members}
              />
              <UsageMeter
                label="Monthly Runs"
                used={billing.usage.monthly_runs}
                limit={billing.limits.max_monthly_runs}
              />
              <UsageMeter
                label="Monthly AI Spend"
                used={billing.usage.monthly_ai_spend_usd}
                limit={billing.monthly_ai_cost_cap_usd}
                formatValue={(v) => `$${v.toFixed(2)}`}
              />
            </div>
          )}

          <div className="grid gap-4 md:grid-cols-3">
            {PLANS.map((plan) => {
              const isCurrent = currentPlan === plan.id;
              const isPaid = plan.id === 'starter' || plan.id === 'pro';
              return (
                <div
                  key={plan.id}
                  className={`flex flex-col justify-between rounded-[var(--radius-lg)] border p-4 ${
                    isCurrent
                      ? 'border-[var(--primary)] bg-[var(--primary)]/5'
                      : 'border-[var(--border)] bg-[var(--surface)]'
                  }`}
                >
                  <div className="space-y-3">
                    <div className="flex items-center justify-between">
                      <h3 className="text-sm font-semibold text-[var(--text)]">{plan.name}</h3>
                      {isCurrent && (
                        <Badge variant="primary">
                          <Sparkles className="h-3 w-3" />
                          Current
                        </Badge>
                      )}
                    </div>
                    <div className="flex items-baseline gap-1">
                      <span className="text-2xl font-bold text-[var(--text)]">{plan.price}</span>
                      <span className="text-xs text-[var(--text-muted)]">/ month</span>
                    </div>
                    <p className="text-xs text-[var(--text-muted)]">{plan.description}</p>
                    <ul className="space-y-1.5 pt-1 text-xs text-[var(--text)]">
                      {plan.features.map((feat) => (
                        <li key={feat} className="flex items-center gap-2">
                          <Check className="h-3.5 w-3.5 shrink-0 text-[var(--primary)]" />
                          <span>{feat}</span>
                        </li>
                      ))}
                    </ul>
                  </div>

                  <div className="mt-5">
                    {isCurrent ? (
                      <Button variant="secondary" size="sm" className="w-full" disabled>
                        Active Plan
                      </Button>
                    ) : isPaid ? (
                      <Button
                        variant="primary"
                        size="sm"
                        className="w-full"
                        disabled={
                          !isOwner ||
                          stripeMode === 'unconfigured' ||
                          checkoutMutation.isPending
                        }
                        onClick={() => checkoutMutation.mutate(plan.id as 'starter' | 'pro')}
                      >
                        {upgradingPlan === plan.id
                          ? 'Redirecting to Stripe…'
                          : isOwner
                            ? `Upgrade to ${plan.name}`
                            : 'Owner Only'}
                      </Button>
                    ) : (
                      <Button variant="secondary" size="sm" className="w-full" disabled>
                        Included
                      </Button>
                    )}
                  </div>
                </div>
              );
            })}
          </div>

          {stripeMode === 'test' && (
            <p className="text-[11px] text-[var(--text-muted)]">
              Test Mode active (no real charges): Use Stripe test card{' '}
              <code className="text-[var(--text)]">4242 4242 4242 4242</code> with any future expiry
              date and 3-digit CVC.
            </p>
          )}
        </CardContent>
      </Card>

      <Card>
        <CardHeader className="border-b border-[var(--border)]">
          <CardTitle>Notification Preferences</CardTitle>
          <CardDescription>
            Choose which operational events should trigger alerts for your team.
          </CardDescription>
        </CardHeader>

        <CardContent className="divide-y divide-[var(--border)] pt-2">
          {NOTIFICATION_ITEMS.map((item) => (
            <label
              key={item.id}
              htmlFor={item.id}
              className="flex cursor-pointer items-center justify-between gap-4 py-3.5 text-xs"
            >
              <div>
                <p className="font-semibold text-[var(--text)]">{item.title}</p>
                <p className="mt-0.5 text-[var(--text-muted)]">{item.description}</p>
              </div>
              <input
                id={item.id}
                type="checkbox"
                defaultChecked
                className="h-4 w-4 rounded border-[var(--border)] bg-[var(--surface)] accent-[var(--primary)]"
              />
            </label>
          ))}
        </CardContent>
      </Card>
    </div>
  );
}
