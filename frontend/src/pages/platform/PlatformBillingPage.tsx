import { useEffect, useState } from 'react';
import { Link, useSearchParams } from 'react-router-dom';
import { Pagination, QueryState, StatCard, StatusBadge } from '../../components/platform/shared';
import {
  Alert,
  Badge,
  EmptyState,
  Input,
  PageHeader,
  Select,
  Table,
  TableBody,
  TableCell,
  TableHead,
  TableHeader,
  TableRow,
} from '../../components/ui';
import { formatDate, formatNumber, formatUsd, humanize, parsePage } from '../../lib/saFormat';
import { useBillingOverview, useBillingSubscriptions } from '../../lib/saHooks';

const STATUS_OPTIONS = [
  { value: '', label: 'All statuses' },
  { value: 'active', label: 'Active' },
  { value: 'trialing', label: 'On trial' },
  { value: 'past_due', label: 'Past due' },
  { value: 'canceled', label: 'Canceled' },
  { value: 'incomplete', label: 'Incomplete' },
  { value: 'none', label: 'No Subscription' },
];

const PLAN_OPTIONS = ['free', 'starter', 'pro'] as const;

function formatAmount(amountMinor: number | null | undefined, currency: string | null | undefined, interval?: string | null) {
  if (amountMinor == null) return '—';
  const cur = (currency || 'usd').toUpperCase();
  const base = `${formatUsd(amountMinor / 100)} ${cur}`;
  return interval ? `${base} / ${interval}` : base;
}

export default function PlatformBillingPage() {
  const [params, setParams] = useSearchParams();
  const q = params.get('q') ?? '';
  const status = params.get('status') ?? '';
  const plan = params.get('plan') ?? '';
  const page = parsePage(params.get('page'));

  const [draftQ, setDraftQ] = useState(q);

  useEffect(() => {
    const id = window.setTimeout(() => {
      if (draftQ === q) return;
      const next = new URLSearchParams(params);
      if (draftQ) next.set('q', draftQ);
      else next.delete('q');
      next.delete('page');
      setParams(next, { replace: true });
    }, 250);
    return () => window.clearTimeout(id);
  }, [draftQ, params, q, setParams]);

  function update(patch: Record<string, string>) {
    const next = new URLSearchParams(params);
    for (const [k, v] of Object.entries(patch)) {
      if (v) next.set(k, v);
      else next.delete(k);
    }
    setParams(next, { replace: true });
  }

  const overview = useBillingOverview();
  const subs = useBillingSubscriptions({
    page,
    q: q || undefined,
    status: status || undefined,
    plan: plan || undefined,
  });

  const mode = overview.data?.stripe_mode;

  return (
    <div className="space-y-6">
      <PageHeader
        title="Billing & Subscriptions"
        description="Stripe Test Mode subscription overview across all registered companies. Test amounts do not represent real revenue."
        actions={
          <Badge variant="warning" size="sm" className="uppercase">
            TEST MODE ONLY
          </Badge>
        }
      />

      {mode === 'live_blocked' && (
        <Alert kind="error">
          Live Stripe keys (sk_live_) are blocked. Configure a Stripe Test Mode key (sk_test_) in the backend environment.
        </Alert>
      )}
      {mode === 'unconfigured' && (
        <Alert kind="warning">
          Stripe Test Mode is not configured (STRIPE_SECRET_KEY missing). Local synced records are shown below.
        </Alert>
      )}

      <QueryState query={overview} rows={2}>
        {(o) => (
          <section aria-label="Billing summary" className="grid grid-cols-2 gap-3 sm:grid-cols-3 lg:grid-cols-6">
            <StatCard label="Total companies" value={formatNumber(o.total_companies)} />
            <StatCard label="Active subscriptions" value={formatNumber(o.active_subscriptions)} tone="success" />
            <StatCard label="On trial" value={formatNumber(o.trialing_subscriptions)} />
            <StatCard
              label="Past due"
              value={formatNumber(o.past_due_subscriptions)}
              tone={o.past_due_subscriptions > 0 ? 'warning' : 'neutral'}
            />
            <StatCard label="Canceled" value={formatNumber(o.canceled_subscriptions)} />
            <StatCard
              label="Test subscription value"
              value={`${formatUsd(o.total_subscription_value_minor / 100)} ${o.currency.toUpperCase()}`}
              hint="Stripe Test Mode data"
            />
          </section>
        )}
      </QueryState>

      <div className="grid grid-cols-1 gap-3 sm:grid-cols-3">
        <Input
          label="Search company"
          placeholder="Name or slug"
          value={draftQ}
          onChange={(e) => setDraftQ(e.target.value)}
        />
        <Select
          label="Subscription status"
          value={status}
          onChange={(e) => update({ status: e.target.value, page: '' })}
        >
          {STATUS_OPTIONS.map((opt) => (
            <option key={opt.value} value={opt.value}>
              {opt.label}
            </option>
          ))}
        </Select>
        <Select label="Plan" value={plan} onChange={(e) => update({ plan: e.target.value, page: '' })}>
          <option value="">All plans</option>
          {PLAN_OPTIONS.map((p) => (
            <option key={p} value={p}>
              {humanize(p)}
            </option>
          ))}
        </Select>
      </div>

      <QueryState query={subs} rows={6}>
        {(data) =>
          data.items.length === 0 ? (
            <EmptyState
              title="No matching companies"
              description="Try clearing the search or status filters."
            />
          ) : (
            <div>
              <Table aria-label="Company subscriptions">
                <TableHeader>
                  <TableRow>
                    <TableHead>Company</TableHead>
                    <TableHead>Plan</TableHead>
                    <TableHead>Status</TableHead>
                    <TableHead>Amount (Test)</TableHead>
                    <TableHead>Next billing</TableHead>
                    <TableHead>Stripe IDs</TableHead>
                  </TableRow>
                </TableHeader>
                <TableBody>
                  {data.items.map((row) => {
                    const s = row.subscription;
                    return (
                      <TableRow key={row.tenant_id}>
                        <TableCell>
                          <Link
                            to={`/platform/billing/${row.tenant_id}`}
                            className="font-medium text-[var(--text)] hover:text-[var(--primary)] hover:underline"
                          >
                            {row.company_name}
                          </Link>
                          <div className="font-mono text-xs text-[var(--text-subtle)]">{row.company_slug}</div>
                        </TableCell>
                        <TableCell>{s ? humanize(s.plan) : '—'}</TableCell>
                        <TableCell>
                          {s ? <StatusBadge value={s.status} /> : <Badge variant="neutral">No Subscription</Badge>}
                        </TableCell>
                        <TableCell className="whitespace-nowrap tabular-nums">
                          {s ? formatAmount(s.amount_minor, s.currency, s.billing_interval) : '—'}
                        </TableCell>
                        <TableCell className="whitespace-nowrap text-[var(--text-muted)]">
                          {s ? formatDate(s.next_billing_at || s.current_period_end) : '—'}
                        </TableCell>
                        <TableCell className="font-mono text-xs text-[var(--text-muted)]">
                          {s?.stripe_subscription_id || s?.stripe_customer_id ? (
                            <div className="space-y-0.5">
                              {s.stripe_customer_id && <div>{s.stripe_customer_id}</div>}
                              {s.stripe_subscription_id && <div>{s.stripe_subscription_id}</div>}
                            </div>
                          ) : (
                            '—'
                          )}
                        </TableCell>
                      </TableRow>
                    );
                  })}
                </TableBody>
              </Table>
              <Pagination
                page={data.page}
                pageSize={data.page_size}
                total={data.total}
                onPage={(p) => update({ page: String(p) })}
              />
            </div>
          )
        }
      </QueryState>
    </div>
  );
}
