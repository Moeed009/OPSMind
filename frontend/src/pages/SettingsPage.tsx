import { useEffect, useState, type FormEvent } from 'react';
import { Link, useSearchParams } from 'react-router-dom';
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { Check, ExternalLink, ShieldAlert } from 'lucide-react';
import { getErrorMessage } from '../lib/api';
import {
  createCheckoutSession,
  createPortalSession,
  getBillingStatus,
  verifyCheckoutSession,
} from '../lib/billingApi';
import { useActiveTenant } from '../lib/hooks';
import {
  fetchNotificationPreferences,
  updateNotificationPreferences,
  type NotificationPreferences,
} from '../lib/notificationsApi';
import { updateCurrentTenant } from '../lib/settingsApi';
import type { Tenant } from '../lib/types';
import {
  Alert,
  Badge,
  Button,
  Card,
  Input,
  Meter,
  PageHeader,
  PanelHeader,
  Skeleton,
} from '../components/kit';

const NOTIFICATION_ITEMS: Array<{
  key: keyof NotificationPreferences;
  title: string;
  description: string;
}> = [
  { key: 'approvals', title: 'Approvals', description: 'An AI action is waiting for review.' },
  { key: 'run_failures', title: 'Run failures', description: 'A workflow run fails or times out.' },
  {
    key: 'connector_alerts',
    title: 'Connector alerts',
    description: 'A connected account stops working or needs to be signed in again.',
  },
  { key: 'billing', title: 'Billing', description: 'Payment, plan and usage limit changes.' },
  { key: 'team', title: 'Team', description: 'People join or change roles.' },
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

function GeneralPanel({ tenant }: { tenant: Tenant }) {
  const queryClient = useQueryClient();
  const [name, setName] = useState(tenant.name);
  const trimmed = name.trim();

  const rename = useMutation({
    mutationFn: updateCurrentTenant,
    onSuccess: () => {
      void queryClient.invalidateQueries({ queryKey: ['me'] });
      void queryClient.invalidateQueries({ queryKey: ['tenant'] });
    },
  });

  function handleSubmit(event: FormEvent) {
    event.preventDefault();
    if (trimmed && trimmed !== tenant.name) rename.mutate(trimmed);
  }

  return (
    <Card className="overflow-hidden">
      <PanelHeader title="General" />
      <form onSubmit={handleSubmit} className="space-y-5 px-4 py-5 sm:px-5">
        {rename.isError && <Alert>{getErrorMessage(rename.error)}</Alert>}
        {rename.isSuccess && <Alert kind="success">Company name saved.</Alert>}
        <div className="flex max-w-xl flex-col gap-3 sm:flex-row sm:items-end">
          <div className="flex-1">
            <Input
              label="Company name"
              required
              minLength={2}
              maxLength={200}
              value={name}
              onChange={(e) => setName(e.target.value)}
            />
          </div>
          <Button
            type="submit"
            variant="secondary"
            loading={rename.isPending}
            disabled={!trimmed || trimmed === tenant.name}
          >
            Save
          </Button>
        </div>
        <dl className="flex flex-wrap gap-x-10 gap-y-3 text-[13px]">
          {tenant.slug && (
            <div>
              <dt className="text-[var(--text-subtle)]">Workspace ID</dt>
              <dd className="mt-0.5 font-mono text-[var(--text)]">{tenant.slug}</dd>
            </div>
          )}
          {tenant.region && (
            <div>
              <dt className="text-[var(--text-subtle)]">Data region</dt>
              <dd className="mt-0.5 uppercase text-[var(--text)]">{tenant.region}</dd>
            </div>
          )}
        </dl>
      </form>
    </Card>
  );
}

function NotificationsPanel({ tenantId }: { tenantId: string | undefined }) {
  const queryClient = useQueryClient();
  const queryKey = ['notification-preferences', tenantId];
  const prefsQuery = useQuery({
    queryKey,
    queryFn: fetchNotificationPreferences,
    enabled: Boolean(tenantId),
  });

  const save = useMutation({
    mutationFn: updateNotificationPreferences,
    onSuccess: (data) => queryClient.setQueryData(queryKey, data),
  });
  const prefs = save.isPending ? save.variables : prefsQuery.data;

  return (
    <Card className="overflow-hidden">
      <PanelHeader
        title="Notification Preferences"
        description="In-app notifications you receive in this workspace."
      />
      {save.isError && (
        <div className="px-4 pt-4 sm:px-5">
          <Alert>{getErrorMessage(save.error)}</Alert>
        </div>
      )}
      {prefsQuery.isError ? (
        <div className="space-y-3 px-4 py-5 sm:px-5">
          <Alert>{getErrorMessage(prefsQuery.error)}</Alert>
          <Button variant="secondary" size="sm" onClick={() => void prefsQuery.refetch()}>
            Try again
          </Button>
        </div>
      ) : !prefs ? (
        <div className="space-y-3 px-4 py-5 sm:px-5">
          <Skeleton className="h-10 w-full" />
          <Skeleton className="h-10 w-full" />
          <Skeleton className="h-10 w-full" />
        </div>
      ) : (
        <div className="divide-y divide-[var(--border)]">
          {NOTIFICATION_ITEMS.map((item) => (
            <label
              key={item.key}
              className="flex cursor-pointer items-center justify-between gap-4 px-4 py-3.5 text-[13px] sm:px-5"
            >
              <span>
                <span className="block font-medium text-[var(--text)]">{item.title}</span>
                <span className="text-[var(--text-muted)]">{item.description}</span>
              </span>
              <input
                type="checkbox"
                checked={prefs[item.key]}
                disabled={save.isPending}
                onChange={(e) => save.mutate({ ...prefs, [item.key]: e.target.checked })}
                className="h-4 w-4 shrink-0 accent-[var(--primary-solid)]"
              />
            </label>
          ))}
        </div>
      )}
    </Card>
  );
}

export default function SettingsPage() {
  const { active } = useActiveTenant();
  const queryClient = useQueryClient();
  const [searchParams, setSearchParams] = useSearchParams();
  // Stripe returns through a full page load, so the cancel notice is known at mount.
  const [banner, setBanner] = useState<{ kind: 'success' | 'error'; text: string } | null>(() =>
    searchParams.get('billing') === 'canceled'
      ? { kind: 'error', text: 'Stripe checkout was canceled. No charges were made.' }
      : null,
  );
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
      <div className="mx-auto max-w-md py-20 text-center">
        <ShieldAlert className="mx-auto h-6 w-6 text-[var(--text-subtle)]" />
        <h1 className="mt-3 text-lg font-semibold text-[var(--text)]">Admin Access Required</h1>
        <p className="mt-1.5 text-sm text-[var(--text-muted)]">
          Only workspace owners and admins can view or change these settings.
        </p>
        <Link
          to="/"
          className="mt-5 inline-flex h-9 items-center rounded-[var(--radius-lg)] border border-[var(--border)] bg-[var(--surface)] px-3.5 text-sm font-medium text-[var(--text)] hover:border-[var(--border-hover)]"
        >
          Back to dashboard
        </Link>
      </div>
    );
  }

  const billing = billingQuery.data;
  const currentPlan = billing?.plan ?? (active?.plan as 'free' | 'starter' | 'pro') ?? 'free';
  const currentPlanLabel = billing?.plan_display_name ?? currentPlan.toUpperCase();
  const billingStatus = billing?.status ?? 'active';
  const stripeMode = billing?.stripe_mode ?? 'unconfigured';

  return (
    <div className="mx-auto max-w-5xl space-y-6">
      <PageHeader
        title="Workspace Settings"
        description={
          active
            ? `Company details, billing and notifications for ${active.name}.`
            : 'Company details, billing and notifications.'
        }
      />

      {banner && (
        <Alert kind={banner.kind} onClose={() => setBanner(null)}>
          {banner.text}
        </Alert>
      )}

      {billingStatus === 'past_due' && (
        <Alert kind="warning">
          <div className="flex flex-wrap items-center justify-between gap-3">
            <span>
              Your last subscription payment failed. Update your payment method to avoid a downgrade
              to Free.
            </span>
            {isOwner && (
              <Button
                variant="secondary"
                size="sm"
                onClick={() => portalMutation.mutate()}
                disabled={portalMutation.isPending}
              >
                Update card
              </Button>
            )}
          </div>
        </Alert>
      )}

      {billing?.cancel_at_period_end && billing.current_period_end && (
        <Alert kind="warning">
          Your subscription is set to cancel on{' '}
          <strong>{new Date(billing.current_period_end).toLocaleDateString()}</strong>. You keep{' '}
          {currentPlanLabel} access until then.
        </Alert>
      )}

      {active && <GeneralPanel key={active.id} tenant={active} />}

      <Card className="overflow-hidden">
        <PanelHeader
          title={
            <>
              Billing
              {stripeMode === 'test' && <Badge variant="warning">Test mode</Badge>}
              {stripeMode === 'live' && <Badge variant="success">Live</Badge>}
              {billing && stripeMode === 'unconfigured' && <Badge>Not configured</Badge>}
            </>
          }
          description={
            <>
              {currentPlanLabel} plan,{' '}
              <span className="lowercase">{billingStatus.replace(/_/g, ' ')}</span>
              {billing?.current_period_end
                ? `. Renews ${new Date(billing.current_period_end).toLocaleDateString()}`
                : ''}
            </>
          }
          action={
            isOwner &&
            billing?.has_stripe_customer && (
              <Button
                variant="secondary"
                size="sm"
                onClick={() => portalMutation.mutate()}
                disabled={portalMutation.isPending}
              >
                <ExternalLink className="h-3.5 w-3.5" />
                {portalMutation.isPending ? 'Opening' : 'Manage billing'}
              </Button>
            )
          }
        />

        <div className="space-y-6 px-4 py-5 sm:px-5">
          {billingQuery.isError && (
            <Alert>
              <div className="flex flex-wrap items-center justify-between gap-3">
                <span>{getErrorMessage(billingQuery.error)}</span>
                <Button variant="secondary" size="sm" onClick={() => void billingQuery.refetch()}>
                  Try again
                </Button>
              </div>
            </Alert>
          )}
          {billingQuery.isLoading && <Skeleton className="h-16 w-full" />}
          {billing && (
            <div className="grid gap-x-8 gap-y-5 sm:grid-cols-2">
              <Meter
                label="Active workflows"
                used={billing.usage.active_workflows}
                limit={billing.limits.max_active_workflows}
              />
              <Meter
                label="Team members"
                used={billing.usage.members}
                limit={billing.limits.max_members}
              />
              <Meter
                label="Runs this month"
                used={billing.usage.monthly_runs}
                limit={billing.limits.max_monthly_runs}
              />
              <Meter
                label="AI spend this month"
                used={billing.usage.monthly_ai_spend_usd}
                limit={billing.monthly_ai_cost_cap_usd}
                format={(v) => `$${v.toFixed(2)}`}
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
                  className={`flex flex-col rounded-[var(--radius-lg)] border p-5 ${
                    isCurrent
                      ? 'border-[var(--primary)] bg-[var(--primary-soft)]'
                      : 'border-[var(--border)]'
                  }`}
                >
                  <div className="flex items-center justify-between">
                    <h3 className="text-sm font-semibold text-[var(--text)]">{plan.name}</h3>
                    {isCurrent && <Badge variant="primary">Current</Badge>}
                  </div>
                  <p className="mt-2 flex items-baseline gap-1">
                    <span className="text-2xl font-semibold tracking-tight text-[var(--text)]">
                      {plan.price}
                    </span>
                    <span className="text-[13px] text-[var(--text-muted)]">per month</span>
                  </p>
                  <p className="mt-2 text-[13px] text-[var(--text-muted)]">{plan.description}</p>
                  <ul className="mt-4 flex-1 space-y-2 text-[13px] text-[var(--text)]">
                    {plan.features.map((feat) => (
                      <li key={feat} className="flex items-start gap-2">
                        <Check className="mt-0.5 h-4 w-4 shrink-0 text-[var(--text-subtle)]" />
                        {feat}
                      </li>
                    ))}
                  </ul>
                  <div className="mt-5">
                    {isCurrent ? (
                      <Button variant="secondary" className="w-full" disabled>
                        Current plan
                      </Button>
                    ) : isPaid ? (
                      <Button
                        className="w-full"
                        disabled={
                          !isOwner || stripeMode === 'unconfigured' || checkoutMutation.isPending
                        }
                        onClick={() => checkoutMutation.mutate(plan.id as 'starter' | 'pro')}
                      >
                        {upgradingPlan === plan.id
                          ? 'Redirecting to Stripe'
                          : isOwner
                            ? `Upgrade to ${plan.name}`
                            : 'Owner only'}
                      </Button>
                    ) : (
                      <Button variant="secondary" className="w-full" disabled>
                        Included
                      </Button>
                    )}
                  </div>
                </div>
              );
            })}
          </div>

          {stripeMode === 'test' && (
            <p className="text-xs text-[var(--text-muted)]">
              Test mode makes no real charges. Use Stripe test card{' '}
              <code className="font-mono text-[var(--text)]">4242 4242 4242 4242</code> with any
              future expiry date and 3-digit CVC.
            </p>
          )}
        </div>
      </Card>

      <NotificationsPanel tenantId={active?.id} />
    </div>
  );
}
