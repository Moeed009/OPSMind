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
import { ThemeProvider } from '../../lib/theme';
import type { AiControl, OpsConnection, OpsRun, OpsWorkflow, StorageJob } from '../../lib/saTypes';
import PlatformOperationsPage from './PlatformOperationsPage';

const saApiMock = vi.hoisted(() => vi.fn());
vi.mock('../../lib/saApi', async (importOriginal) => ({
  ...(await importOriginal<typeof import('../../lib/saApi')>()),
  saApi: saApiMock,
}));

const TENANT = { tenant_id: 't1', tenant_name: 'Acme Corp', department_id: 'd1' };
const run = (o: Partial<OpsRun> = {}): OpsRun => ({
  ...TENANT,
  run_id: 'r1',
  workflow_id: 'w1',
  workflow_name: 'Invoice intake',
  status: 'running',
  trigger_source: 'manual',
  created_at: '2026-01-15T10:00:00Z',
  started_at: null,
  finished_at: null,
  cancel_requested_at: null,
  ...o,
});
const workflow = (o: Partial<OpsWorkflow> = {}): OpsWorkflow => ({
  ...TENANT,
  workflow_id: 'w1',
  workflow_name: 'Invoice intake',
  state: 'active',
  platform_paused_at: null,
  ...o,
});
const connection = (o: Partial<OpsConnection> = {}): OpsConnection => ({
  ...TENANT,
  connection_id: 'c1',
  provider: 'gmail',
  status: 'healthy',
  last_health_check_at: null,
  ...o,
});

type Post = () => unknown;
let posts: Record<string, Post>;

const ai = (o: Partial<AiControl> = {}): AiControl => ({
  mode: 'default',
  reason: null,
  updated_at: '2026-01-15T10:00:00Z',
  default_primary: 'groq',
  default_fallback: 'gemini',
  groq_configured: true,
  gemini_configured: true,
  ...o,
});

function setup(
  data: {
    runs?: OpsRun[];
    workflows?: OpsWorkflow[];
    connections?: OpsConnection[];
    'storage-cleanup'?: StorageJob[];
  },
  aiControl: AiControl = ai(),
  ui: ReactNode = <PlatformOperationsPage />,
) {
  posts = {};
  saApiMock.mockImplementation(async (path: string, options: { method?: string } = {}) => {
    const bare = path.split('?')[0];
    if (options.method === 'POST') {
      const post = posts[bare];
      if (!post) throw new Error(`Unexpected POST ${bare}`);
      return post();
    }
    if (bare === '/ops/ai-control') return aiControl;
    if (bare === '/auth/me') return { id: 'a', email: 'root@p.example', full_name: null, last_login_at: null };
    const items = data[bare.replace('/ops/', '') as keyof typeof data] ?? [];
    return { items, total: items.length, page: 1, page_size: 25 };
  });
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  render(
    <ThemeProvider>
      <TooltipProvider>
        <ToastProvider>
          <QueryClientProvider client={client}>
            <MemoryRouter>
              {ui}
            </MemoryRouter>
          </QueryClientProvider>
        </ToastProvider>
      </TooltipProvider>
    </ThemeProvider>,
  );
  return userEvent.setup();
}

const postCalls = () => saApiMock.mock.calls.filter(([, o]) => o?.method === 'POST');

beforeEach(() => {
  saApiMock.mockReset();
});
afterEach(() => cleanup());

describe('PlatformOperationsPage', () => {
  it('cancels a run only after a reason is given and then refreshes the list', async () => {
    const user = setup({ runs: [run()] });
    posts['/ops/runs/r1/cancel'] = () => ({ run_id: 'r1', state: 'cancelling' });
    await user.click(await screen.findByRole('button', { name: 'Cancel' }));
    const dialog = await screen.findByRole('dialog');
    expect(dialog.textContent).toContain('Invoice intake (Acme Corp)');
    const confirm = within(dialog).getByRole('button', { name: 'Cancel run' });
    expect((confirm as HTMLButtonElement).disabled).toBe(true);
    await user.type(within(dialog).getByLabelText('Reason'), 'Stuck run');
    const gets = saApiMock.mock.calls.length;
    await user.click(confirm);
    await waitFor(() => expect(screen.queryByRole('dialog')).toBeNull());
    expect(postCalls()).toEqual([['/ops/runs/r1/cancel', { method: 'POST', body: { reason: 'Stuck run' } }]]);
    await waitFor(() => expect(saApiMock.mock.calls.length).toBeGreaterThan(gets + 1));
    expect((await screen.findAllByText('Cancellation requested')).length).toBeGreaterThan(0);
  });

  it('shows Cancelling and no button once requested, and no action on finished runs', async () => {
    setup({
      runs: [
        run({ cancel_requested_at: '2026-01-15T10:01:00Z' }),
        run({ run_id: 'r2', status: 'cancelled', cancel_requested_at: '2026-01-15T10:01:00Z' }),
        run({ run_id: 'r3', status: 'succeeded' }),
      ],
    });
    expect((await screen.findAllByText('Cancelling…')).length).toBe(1);
    expect(screen.queryByRole('button', { name: 'Cancel' })).toBeNull();
  });

  it('keeps the dialog open with the server message when an action is refused', async () => {
    const user = setup({ workflows: [workflow({ state: 'paused', platform_paused_at: '2026-01-15T10:00:00Z' })] });
    posts['/ops/workflows/w1/resume'] = () => {
      throw new ApiError(409, 'Company is not active');
    };
    await user.click(screen.getByRole('tab', { name: 'Workflows' }));
    await user.click(await screen.findByRole('button', { name: 'Resume' }));
    const dialog = await screen.findByRole('dialog');
    await user.type(within(dialog).getByLabelText('Reason'), 'Incident over');
    await user.click(within(dialog).getByRole('button', { name: 'Resume workflow' }));
    expect(await within(dialog).findByText('Company is not active')).toBeTruthy();
  });

  it('offers pause for active workflows and resume for held ones only', async () => {
    const user = setup({
      workflows: [
        workflow(),
        workflow({ workflow_id: 'w2', state: 'paused' }),
        workflow({ workflow_id: 'w3', state: 'draft', platform_paused_at: '2026-01-15T10:00:00Z' }),
      ],
    });
    posts['/ops/workflows/w1/pause'] = () => ({ workflow_id: 'w1', state: 'paused' });
    await user.click(screen.getByRole('tab', { name: 'Workflows' }));
    expect((await screen.findAllByRole('button', { name: 'Resume' })).length).toBe(1);
    await user.click(screen.getByRole('button', { name: 'Pause' }));
    const dialog = await screen.findByRole('dialog');
    await user.type(within(dialog).getByLabelText('Reason'), 'Abuse report');
    await user.click(within(dialog).getByRole('button', { name: 'Pause workflow' }));
    await waitFor(() => expect(postCalls()[0]?.[0]).toBe('/ops/workflows/w1/pause'));
  });

  it('polls healthy connections only', async () => {
    const user = setup({ connections: [connection(), connection({ connection_id: 'c2', status: 'error' })] });
    posts['/ops/connections/c1/poll'] = () => ({ connection_id: 'c1', state: 'queued' });
    await user.click(screen.getByRole('tab', { name: 'Connections' }));
    const buttons = await screen.findAllByRole('button', { name: 'Poll now' });
    expect(buttons.map((b) => (b as HTMLButtonElement).disabled)).toEqual([false, true]);
    await user.click(buttons[0]);
    const dialog = await screen.findByRole('dialog');
    await user.type(within(dialog).getByLabelText('Reason'), 'Missed emails');
    await user.click(within(dialog).getByRole('button', { name: 'Poll now' }));
    await waitFor(() => expect(postCalls()[0]?.[0]).toBe('/ops/connections/c1/poll'));
  });

  it('turns AI off only after the exact phrase is typed', async () => {
    const user = setup({});
    posts['/ops/ai-control'] = () => ai({ mode: 'all_off' });
    await user.click(screen.getByRole('tab', { name: 'AI provider' }));
    await user.click(await screen.findByRole('button', { name: 'Use AI off' }));
    const dialog = await screen.findByRole('dialog');
    const confirm = within(dialog).getByRole('button', { name: 'Change mode' }) as HTMLButtonElement;
    await user.type(within(dialog).getByLabelText('Reason'), 'Data leak');
    await user.type(within(dialog).getByLabelText('Type: DISABLE AI'), 'disable ai');
    expect(confirm.disabled).toBe(true);
    await user.clear(within(dialog).getByLabelText('Type: DISABLE AI'));
    await user.type(within(dialog).getByLabelText('Type: DISABLE AI'), 'DISABLE AI');
    await user.click(confirm);
    await waitFor(() =>
      expect(postCalls()).toEqual([
        [
          '/ops/ai-control',
          { method: 'POST', body: { mode: 'all_off', reason: 'Data leak', confirmation_phrase: 'DISABLE AI' } },
        ],
      ]),
    );
  });

  it('switches provider without a phrase and blocks a provider that has no key', async () => {
    const user = setup({}, ai({ gemini_configured: false }));
    posts['/ops/ai-control'] = () => ai({ mode: 'groq_only' });
    await user.click(screen.getByRole('tab', { name: 'AI provider' }));
    expect(
      ((await screen.findByRole('button', { name: 'Use Gemini only' })) as HTMLButtonElement).disabled,
    ).toBe(true);
    await user.click(screen.getByRole('button', { name: 'Use Groq only' }));
    const dialog = await screen.findByRole('dialog');
    expect(within(dialog).queryByLabelText(/^Type:/)).toBeNull();
    await user.type(within(dialog).getByLabelText('Reason'), 'Gemini outage');
    await user.click(within(dialog).getByRole('button', { name: 'Change mode' }));
    await waitFor(() =>
      expect(postCalls()[0]?.[1].body).toEqual({ mode: 'groq_only', reason: 'Gemini outage' }),
    );
  });

  it('retries only storage jobs that gave up', async () => {
    const job: StorageJob = {
      id: 'j1',
      former_tenant_id: 'gone-1',
      status: 'dead',
      attempts: 8,
      next_attempt_at: '2026-01-15T10:00:00Z',
      last_error: 'http_500',
      created_at: '2026-01-15T10:00:00Z',
    };
    const user = setup({ 'storage-cleanup': [job, { ...job, id: 'j2', status: 'pending', attempts: 1 }] });
    posts['/ops/storage-cleanup/j1/retry'] = () => ({ ...job, status: 'pending' });
    await user.click(screen.getByRole('tab', { name: 'Storage' }));
    const buttons = await screen.findAllByRole('button', { name: 'Retry' });
    expect(buttons.length).toBe(1);
    await user.click(buttons[0]);
    const dialog = await screen.findByRole('dialog');
    await user.type(within(dialog).getByLabelText('Reason'), 'Storage is back');
    await user.click(within(dialog).getByRole('button', { name: 'Retry' }));
    await waitFor(() => expect(postCalls()[0]?.[0]).toBe('/ops/storage-cleanup/j1/retry'));
  });

  it.each([
    ['all_off', true],
    ['gemini_only', true],
    ['default', false],
  ] as const)('shows the platform-wide AI banner for %s: %s', async (mode, shown) => {
    setup(
      {},
      ai({ mode }),
      <Routes>
        <Route path="/" element={<PlatformShell />}>
          <Route index element={<div>Content</div>} />
        </Route>
      </Routes>,
    );
    await screen.findByText('root@p.example');
    await waitFor(() => expect(saApiMock.mock.calls.some(([p]) => p === '/ops/ai-control')).toBe(true));
    if (shown) expect(await screen.findByText(/AI override active/)).toBeTruthy();
    else expect(screen.queryByText(/AI override active/)).toBeNull();
  });
});
