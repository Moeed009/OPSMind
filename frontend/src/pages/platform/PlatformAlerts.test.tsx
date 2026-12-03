// @vitest-environment jsdom
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { cleanup, render, screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import type { ReactNode } from 'react';
import { MemoryRouter, Route, Routes } from 'react-router-dom';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import PlatformShell from '../../components/platform/PlatformShell';
import { ToastProvider, TooltipProvider } from '../../components/ui';
import { ApiError } from '../../lib/api';
import { alertDetail } from '../../lib/saFormat';
import type { AlertSummary, PlatformAlert } from '../../lib/saTypes';
import { ThemeProvider } from '../../lib/theme';
import PlatformAlertsPage from './PlatformAlertsPage';

const saApiMock = vi.hoisted(() => vi.fn());
vi.mock('../../lib/saApi', async (importOriginal) => ({
  ...(await importOriginal<typeof import('../../lib/saApi')>()),
  saApi: saApiMock,
}));

const alert = (o: Partial<PlatformAlert> = {}): PlatformAlert => ({
  id: 'a1',
  kind: 'run_queued_stuck',
  severity: 'warning',
  status: 'open',
  tenant_id: 't1',
  tenant_name: 'Acme Corp',
  details: { count: 3, run_ids: ['r1'] },
  first_seen_at: '2026-01-15T10:00:00Z',
  last_seen_at: '2026-01-15T10:05:00Z',
  resolved_at: null,
  acknowledged_at: null,
  ...o,
});

const summary = (o: Partial<AlertSummary> = {}): AlertSummary => ({
  critical: 0,
  warning: 0,
  acknowledged: 0,
  critical_kinds: [],
  infra_checked: true,
  ...o,
});

function setup(items: PlatformAlert[], sum: AlertSummary = summary(), ui: ReactNode = <PlatformAlertsPage />) {
  saApiMock.mockImplementation(async (path: string, options: { method?: string } = {}) => {
    const bare = path.split('?')[0];
    if (options.method === 'POST') return alert({ status: 'acknowledged' });
    if (bare === '/alerts') return { items, total: items.length, page: 1, page_size: 25 };
    if (bare === '/alerts/summary') return sum;
    if (bare === '/ops/ai-control') return { mode: 'default' };
    if (bare === '/auth/me') return { id: 'a', email: 'root@p.example', full_name: null, last_login_at: null };
    throw new Error(`Unexpected request ${bare}`);
  });
  render(
    <ThemeProvider>
      <TooltipProvider>
        <ToastProvider>
          <QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>
            <MemoryRouter>{ui}</MemoryRouter>
          </QueryClientProvider>
        </ToastProvider>
      </TooltipProvider>
    </ThemeProvider>,
  );
  return userEvent.setup();
}

const shell = (
  <Routes>
    <Route path="/" element={<PlatformShell />}>
      <Route index element={<div>Content</div>} />
    </Route>
  </Routes>
);

beforeEach(() => {
  saApiMock.mockReset();
});
afterEach(() => cleanup());

describe('PlatformAlertsPage', () => {
  it('lists alerts and acknowledges one only with a reason', async () => {
    const user = setup([alert(), alert({ id: 'a2', status: 'acknowledged', kind: 'queue_backlog', tenant_id: null })]);
    expect(await screen.findByText('Runs stuck in queue')).toBeTruthy();
    const buttons = screen.getAllByRole('button', { name: 'Acknowledge' });
    expect(buttons.length).toBe(1);
    await user.click(buttons[0]);
    const dialog = await screen.findByRole('dialog');
    const confirm = within(dialog).getByRole('button', { name: 'Acknowledge' }) as HTMLButtonElement;
    expect(confirm.disabled).toBe(true);
    await user.type(within(dialog).getByLabelText('Reason'), 'Looking into it');
    await user.click(confirm);
    await waitFor(() => expect(screen.queryByRole('dialog')).toBeNull());
    const posts = saApiMock.mock.calls.filter(([, o]) => o?.method === 'POST');
    expect(posts).toEqual([['/alerts/a1/acknowledge', { method: 'POST', body: { reason: 'Looking into it' } }]]);
  });

  it('keeps the dialog open with the server message when refused', async () => {
    const user = setup([alert()]);
    await user.click(await screen.findByRole('button', { name: 'Acknowledge' }));
    saApiMock.mockRejectedValueOnce(new ApiError(409, 'Alert is already resolved'));
    const dialog = await screen.findByRole('dialog');
    await user.type(within(dialog).getByLabelText('Reason'), 'Looking');
    await user.click(within(dialog).getByRole('button', { name: 'Acknowledge' }));
    expect(await within(dialog).findByText('Alert is already resolved')).toBeTruthy();
  });

  it('sends the filters', async () => {
    const user = setup([]);
    expect(await screen.findByText('No alerts')).toBeTruthy();
    await user.selectOptions(screen.getByLabelText('Status'), 'resolved');
    await user.selectOptions(screen.getByLabelText('Severity'), 'critical');
    await waitFor(() =>
      expect(saApiMock.mock.calls.at(-1)?.[0]).toBe('/alerts?page=1&page_size=25&status=resolved&severity=critical'),
    );
  });

  it('describes details without showing raw data', () => {
    expect(alertDetail(alert())).toBe('3 affected.');
    expect(alertDetail(alert({ kind: 'failure_spike', details: { failed: 12, total: 20 } }))).toBe(
      '12 of 20 runs failed in the last hour.',
    );
    expect(alertDetail(alert({ kind: 'beat_down', details: {} }))).toBe('No heartbeat recorded yet.');
    expect(alertDetail(alert({ kind: 'redis_down', details: {} }))).toBe('');
  });
});

describe('Platform shell alerts', () => {
  it('shows a critical banner and the open count in the navigation', async () => {
    setup([], summary({ critical: 1, warning: 2, critical_kinds: ['beat_down'] }), shell);
    expect(await screen.findByText(/Scheduler is not running/)).toBeTruthy();
    expect(screen.getAllByRole('link', { name: /^Alerts.*3.*open$/ }).length).toBeGreaterThan(0);
  });

  it('shows no banner or count for warnings already acknowledged', async () => {
    setup([], summary({ acknowledged: 4 }), shell);
    await waitFor(() => expect(saApiMock.mock.calls.some(([p]) => p === '/alerts/summary')).toBe(true));
    expect(screen.getAllByRole('link', { name: 'Alerts' }).length).toBeGreaterThan(0);
    expect(screen.queryByText(/Critical:/)).toBeNull();
  });
});
