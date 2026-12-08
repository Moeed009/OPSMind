// @vitest-environment jsdom
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { cleanup, render, screen } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import type { ReactElement } from 'react';
import { MemoryRouter, Route, Routes } from 'react-router-dom';
import { afterEach, describe, expect, it, vi } from 'vitest';
import { ToastProvider } from '../../components/ui';
import { ThemeProvider } from '../../lib/theme';
import PlatformBillingDetailPage from './PlatformBillingDetailPage';
import PlatformBillingPage from './PlatformBillingPage';

type Handler = (url: URL, init?: RequestInit) => Response | Promise<Response>;

function json(body: unknown, status = 200): Response {
  return new Response(JSON.stringify(body), { status, headers: { 'Content-Type': 'application/json' } });
}

function serve(routes: Record<string, Handler>) {
  const calls: Array<{ method: string; path: string; search: string }> = [];
  const fn = vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
    const raw = typeof input === 'string' ? input : input.toString();
    const url = new URL(raw, 'http://localhost');
    const method = (init?.method ?? 'GET').toUpperCase();
    const path = url.pathname.replace(/^\/superadmin/, '');
    calls.push({ method, path, search: url.search });
    const handler = routes[`${method} ${path}`];
    if (!handler) return json({ detail: `unmocked ${method} ${path}` }, 404);
    return handler(url, init);
  });
  vi.stubGlobal('fetch', fn);
  return { fn, calls };
}

function renderAt(initial: string, element: ReactElement) {
  const qc = new QueryClient({ defaultOptions: { queries: { retry: false }, mutations: { retry: false } } });
  return render(
    <ThemeProvider>
      <ToastProvider>
        <QueryClientProvider client={qc}>
          <MemoryRouter initialEntries={[initial]}>
            <Routes>{element}</Routes>
          </MemoryRouter>
        </QueryClientProvider>
      </ToastProvider>
    </ThemeProvider>,
  );
}

afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
  vi.clearAllMocks();
});

const COMPANY_ID = '00000000-0000-0000-0000-000000000099';

describe('Super Admin Billing pages (Stripe Test Mode)', () => {
  it('renders TEST MODE badge, billing KPIs, and No Subscription label on /platform/billing', async () => {
    serve({
      'GET /billing/overview': () =>
        json({
          stripe_mode: 'test',
          test_mode_enforced: true,
          total_companies: 3,
          active_subscriptions: 1,
          trialing_subscriptions: 1,
          past_due_subscriptions: 0,
          canceled_subscriptions: 0,
          no_subscription_companies: 1,
          total_subscription_value_minor: 12800,
          currency: 'usd',
        }),
      'GET /billing/subscriptions': () =>
        json({
          items: [
            {
              tenant_id: COMPANY_ID,
              company_name: 'Acme Inc',
              company_slug: 'acme',
              company_status: 'active',
              owner_email: 'owner@acme.io',
              subscription: {
                plan: 'pro',
                status: 'active',
                amount_minor: 9900,
                currency: 'usd',
                billing_interval: 'month',
                current_period_end: '2027-01-01T00:00:00Z',
                next_billing_at: '2027-01-01T00:00:00Z',
                cancel_at_period_end: false,
                stripe_customer_id: 'cus_test_1',
                stripe_subscription_id: 'sub_test_1',
                has_stripe_subscription: true,
              },
            },
            {
              tenant_id: '00000000-0000-0000-0000-000000000100',
              company_name: 'Free Startup',
              company_slug: 'free-startup',
              company_status: 'active',
              owner_email: 'founder@free.io',
              subscription: null,
            },
          ],
          total: 2,
          page: 1,
          page_size: 25,
        }),
    });

    renderAt('/platform/billing', <Route path="/platform/billing" element={<PlatformBillingPage />} />);

    expect(await screen.findByText('TEST MODE ONLY')).toBeTruthy();
    expect(await screen.findByText('Acme Inc')).toBeTruthy();
    expect(screen.getByText('Free Startup')).toBeTruthy();
    expect(screen.getAllByText('No Subscription').length).toBeGreaterThan(0);
    expect(screen.getByText('cus_test_1')).toBeTruthy();
  });

  it('renders company subscription details, invoice history, hosted invoice link, and sync action', async () => {
    const { calls } = serve({
      'GET /billing/companies/00000000-0000-0000-0000-000000000099': () =>
        json({
          stripe_mode: 'test',
          test_mode_enforced: true,
          tenant_id: COMPANY_ID,
          company_name: 'Acme Inc',
          company_slug: 'acme',
          company_status: 'active',
          owner_name: 'Alice Owner',
          owner_email: 'owner@acme.io',
          current_subscription: {
            plan: 'starter',
            status: 'trialing',
            amount_minor: 2900,
            currency: 'usd',
            billing_interval: 'month',
            started_at: '2026-12-01T00:00:00Z',
            current_period_start: '2026-12-01T00:00:00Z',
            current_period_end: '2026-12-15T00:00:00Z',
            next_billing_at: '2026-12-15T00:00:00Z',
            ended_at: null,
            trial_start: '2026-12-01T00:00:00Z',
            trial_end: '2026-12-15T00:00:00Z',
            cancel_at_period_end: false,
            stripe_customer_id: 'cus_test_99',
            stripe_subscription_id: 'sub_test_99',
            has_stripe_subscription: true,
          },
          subscription_history: [],
          invoices: [
            {
              id: '00000000-0000-0000-0000-000000000201',
              stripe_invoice_id: 'in_test_201',
              stripe_subscription_id: 'sub_test_99',
              number: 'INV-TEST-201',
              status: 'paid',
              currency: 'usd',
              amount_due: 2900,
              amount_paid: 2900,
              amount_refunded: 0,
              period_start: '2026-12-01T00:00:00Z',
              period_end: '2027-01-01T00:00:00Z',
              invoiced_at: '2026-12-01T00:00:00Z',
              paid_at: '2026-12-01T00:01:00Z',
              hosted_invoice_url: 'https://invoice.stripe.com/i/acct_test/201',
            },
          ],
        }),
      'POST /billing/companies/00000000-0000-0000-0000-000000000099/sync': () =>
        json({
          tenant_id: COMPANY_ID,
          subscriptions_synced: 1,
          invoices_synced: 1,
          stripe_customer_id: 'cus_test_99',
        }),
    });

    const u = userEvent.setup();
    renderAt(
      `/platform/billing/${COMPANY_ID}`,
      <Route path="/platform/billing/:id" element={<PlatformBillingDetailPage />} />,
    );

    expect(await screen.findByText('cus_test_99')).toBeTruthy();
    expect(screen.getByText('sub_test_99')).toBeTruthy();
    expect(screen.getByText('INV-TEST-201')).toBeTruthy();
    const link = screen.getByRole('link', { name: /View invoice/i }) as HTMLAnchorElement;
    expect(link.href).toBe('https://invoice.stripe.com/i/acct_test/201');

    await u.click(screen.getByRole('button', { name: /Sync from Stripe/i }));
    expect(calls.some((c) => c.method === 'POST' && c.path === `/billing/companies/${COMPANY_ID}/sync`)).toBe(true);
  });
});
