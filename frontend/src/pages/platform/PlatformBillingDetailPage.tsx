import { ArrowLeft, ExternalLink, RefreshCw } from 'lucide-react';
import { Link, useParams } from 'react-router-dom';
import { QueryState, SectionCard, StatusBadge } from '../../components/platform/shared';
import {
  Alert,
  Badge,
  Button,
  EmptyState,
  PageHeader,
  Table,
  TableBody,
  TableCell,
  TableHead,
  TableHeader,
  TableRow,
  useToast,
} from '../../components/ui';
import { getErrorMessage } from '../../lib/api';
import { formatDate, formatDateTime, formatUsd, humanize } from '../../lib/saFormat';
import { useCompanyBilling, useSyncCompanyBilling } from '../../lib/saHooks';
import type { SubscriptionSummary } from '../../lib/saTypes';

function formatMinor(amount: number | null | undefined, currency: string | null | undefined): string {
  if (amount == null) return '—';
  return `${formatUsd(amount / 100)} ${(currency || 'usd').toUpperCase()}`;
}

function SubscriptionFacts({ sub }: { sub: SubscriptionSummary }) {
  const rows: Array<[string, React.ReactNode]> = [
    ['Subscription plan', humanize(sub.plan)],
    ['Subscription status', <StatusBadge key="st" value={sub.status} />],
    ['Subscription amount (Test)', formatMinor(sub.amount_minor, sub.currency)],
    ['Currency', sub.currency ? sub.currency.toUpperCase() : '—'],
    ['Billing interval', sub.billing_interval ? humanize(sub.billing_interval) : '—'],
    ['Subscription start date', formatDateTime(sub.started_at)],
    ['Current billing period start', formatDateTime(sub.current_period_start)],
    ['Next billing date', formatDateTime(sub.next_billing_at)],
    ['Current billing period end', formatDateTime(sub.current_period_end)],
    ['Subscription end date', formatDateTime(sub.ended_at)],
    ['Trial start date', formatDateTime(sub.trial_start)],
    ['Trial end date', formatDateTime(sub.trial_end)],
    ['Cancels at period end', sub.cancel_at_period_end ? 'Yes' : 'No'],
    ['Stripe Customer ID', <span key="cus" className="font-mono text-xs">{sub.stripe_customer_id || '—'}</span>],
    ['Stripe Subscription ID', <span key="sub" className="font-mono text-xs">{sub.stripe_subscription_id || '—'}</span>],
  ];

  return (
    <dl className="grid grid-cols-1 gap-x-6 gap-y-3 text-sm sm:grid-cols-2 lg:grid-cols-3">
      {rows.map(([label, value]) => (
        <div key={label}>
          <dt className="text-xs text-[var(--text-muted)]">{label}</dt>
          <dd className="mt-0.5 font-medium text-[var(--text)]">{value}</dd>
        </div>
      ))}
    </dl>
  );
}

export default function PlatformBillingDetailPage() {
  const { id } = useParams<{ id: string }>();
  const { toast } = useToast();
  const billing = useCompanyBilling(id);
  const sync = useSyncCompanyBilling(id ?? '');

  function handleSync() {
    sync.mutate(undefined, {
      onSuccess: (res) => {
        toast({
          title: 'Synced from Stripe Test Mode',
          description: `${res.subscriptions_synced} subscription(s) and ${res.invoices_synced} invoice(s) updated.`,
          variant: 'success',
        });
      },
      onError: (err) => {
        toast({
          title: 'Stripe sync failed',
          description: getErrorMessage(err),
          variant: 'danger',
        });
      },
    });
  }

  return (
    <div className="space-y-6">
      <Link
        to="/platform/billing"
        className="inline-flex items-center gap-1.5 text-xs font-medium text-[var(--text-muted)] hover:text-[var(--text)]"
      >
        <ArrowLeft className="h-3.5 w-3.5" />
        Back to billing
      </Link>

      <QueryState query={billing} rows={6}>
        {(data) => (
          <>
            <PageHeader
              title={data.company_name}
              description={`${data.company_slug}${data.owner_email ? ` · Owner: ${data.owner_email}` : ''}`}
              actions={
                <div className="flex flex-wrap items-center gap-2">
                  <Badge variant="warning" size="sm" className="uppercase">
                    TEST MODE
                  </Badge>
                  <Button
                    variant="outline"
                    size="sm"
                    onClick={handleSync}
                    loading={sync.isPending}
                    disabled={data.stripe_mode !== 'test'}
                  >
                    <RefreshCw className="h-3.5 w-3.5" />
                    Sync from Stripe
                  </Button>
                </div>
              }
            />

            {data.stripe_mode === 'live_blocked' && (
              <Alert kind="error">
                Live Stripe keys (sk_live_) are blocked. Configure a Stripe Test Mode key (sk_test_) to sync live data.
              </Alert>
            )}

            <SectionCard title="Current Subscription (Stripe Test Mode)">
              {data.current_subscription ? (
                <SubscriptionFacts sub={data.current_subscription} />
              ) : (
                <EmptyState
                  title="No Subscription"
                  description="This company does not have an active or historical Stripe subscription."
                />
              )}
            </SectionCard>

            <SectionCard title="Subscription History">
              {data.subscription_history.length === 0 ? (
                <p className="text-sm text-[var(--text-muted)]">No Subscription records found for this company.</p>
              ) : (
                <Table aria-label="Subscription history">
                  <TableHeader>
                    <TableRow>
                      <TableHead>Plan</TableHead>
                      <TableHead>Status</TableHead>
                      <TableHead>Amount (Test)</TableHead>
                      <TableHead>Start date</TableHead>
                      <TableHead>Current period</TableHead>
                      <TableHead>End date</TableHead>
                      <TableHead>Stripe Subscription ID</TableHead>
                    </TableRow>
                  </TableHeader>
                  <TableBody>
                    {data.subscription_history.map((s, idx) => (
                      <TableRow key={s.stripe_subscription_id || `sub-${idx}`}>
                        <TableCell>{humanize(s.plan)}</TableCell>
                        <TableCell>
                          <StatusBadge value={s.status} />
                        </TableCell>
                        <TableCell className="whitespace-nowrap tabular-nums">
                          {formatMinor(s.amount_minor, s.currency)}
                          {s.billing_interval ? ` / ${s.billing_interval}` : ''}
                        </TableCell>
                        <TableCell className="whitespace-nowrap text-[var(--text-muted)]">
                          {formatDate(s.started_at)}
                        </TableCell>
                        <TableCell className="whitespace-nowrap text-[var(--text-muted)]">
                          {formatDate(s.current_period_start)} – {formatDate(s.current_period_end)}
                        </TableCell>
                        <TableCell className="whitespace-nowrap text-[var(--text-muted)]">
                          {formatDate(s.ended_at)}
                        </TableCell>
                        <TableCell className="font-mono text-xs text-[var(--text-muted)]">
                          {s.stripe_subscription_id || '—'}
                        </TableCell>
                      </TableRow>
                    ))}
                  </TableBody>
                </Table>
              )}
            </SectionCard>

            <SectionCard title="Invoice & Payment History (Test Mode)">
              {data.invoices.length === 0 ? (
                <p className="text-sm text-[var(--text-muted)]">No invoices recorded yet for this company.</p>
              ) : (
                <Table aria-label="Invoice history">
                  <TableHeader>
                    <TableRow>
                      <TableHead>Invoice</TableHead>
                      <TableHead>Status</TableHead>
                      <TableHead>Amount paid / due</TableHead>
                      <TableHead>Billing period</TableHead>
                      <TableHead>Invoice date</TableHead>
                      <TableHead>Receipt</TableHead>
                    </TableRow>
                  </TableHeader>
                  <TableBody>
                    {data.invoices.map((inv) => (
                      <TableRow key={inv.id}>
                        <TableCell className="font-mono text-xs">
                          {inv.number || inv.stripe_invoice_id}
                        </TableCell>
                        <TableCell>
                          <StatusBadge value={inv.status} />
                        </TableCell>
                        <TableCell className="whitespace-nowrap tabular-nums">
                          {formatMinor(inv.amount_paid, inv.currency)} / {formatMinor(inv.amount_due, inv.currency)}
                        </TableCell>
                        <TableCell className="whitespace-nowrap text-[var(--text-muted)]">
                          {inv.period_start || inv.period_end
                            ? `${formatDate(inv.period_start)} – ${formatDate(inv.period_end)}`
                            : '—'}
                        </TableCell>
                        <TableCell className="whitespace-nowrap text-[var(--text-muted)]">
                          {formatDate(inv.invoiced_at)}
                        </TableCell>
                        <TableCell>
                          {inv.hosted_invoice_url ? (
                            <a
                              href={inv.hosted_invoice_url}
                              target="_blank"
                              rel="noopener noreferrer"
                              className="inline-flex items-center gap-1 text-xs font-medium text-[var(--primary)] hover:underline"
                            >
                              View invoice
                              <ExternalLink className="h-3 w-3" />
                            </a>
                          ) : (
                            <span className="text-xs text-[var(--text-subtle)]">—</span>
                          )}
                        </TableCell>
                      </TableRow>
                    ))}
                  </TableBody>
                </Table>
              )}
            </SectionCard>
          </>
        )}
      </QueryState>
    </div>
  );
}
