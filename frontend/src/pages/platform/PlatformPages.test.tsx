// @vitest-environment jsdom
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { cleanup, render, screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { MemoryRouter, Route, Routes } from 'react-router-dom';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import PlatformShell from '../../components/platform/PlatformShell';
import { ToastProvider, TooltipProvider } from '../../components/ui';
import { ApiError } from '../../lib/api';
import { ThemeProvider } from '../../lib/theme';
import type {
  CompanyDetail,
  CompanySummary,
  Overview,
  Paginated,
  PlatformUser,
  SecurityLog,
  SystemHealth,
} from '../../lib/saTypes';
import PlatformCompaniesPage from './PlatformCompaniesPage';
import PlatformCompanyDetailPage from './PlatformCompanyDetailPage';
import PlatformLoginPage from './PlatformLoginPage';
import PlatformOverviewPage from './PlatformOverviewPage';
import PlatformSecurityLogsPage from './PlatformSecurityLogsPage';
import PlatformSystemHealthPage from './PlatformSystemHealthPage';
import PlatformUserDetailPage from './PlatformUserDetailPage';
import PlatformUsersPage from './PlatformUsersPage';

const saApiMock = vi.hoisted(() => vi.fn());
vi.mock('../../lib/saApi', async (importOriginal) => ({
  ...(await importOriginal<typeof import('../../lib/saApi')>()),
  saApi: saApiMock,
}));
vi.mock('../../lib/payloadCrypto', () => ({ encryptAuthPayload: vi.fn().mockResolvedValue('ENCRYPTED') }));

const COMPANY_ID = '11111111-1111-4111-8111-111111111111';
const USER_ID = '22222222-2222-4222-8222-222222222222';
const ADMIN = { id: 'a', email: 'root@platform.example', full_name: null, last_login_at: null };

type Handler = (options: { method?: string; body?: unknown }) => unknown | Promise<unknown>;

/** Route mocked saApi calls by "METHOD /path" (query string ignored); unknown routes fail the test loudly. */
function serve(handlers: Record<string, Handler>) {
  saApiMock.mockImplementation(async (path: string, options: { method?: string; body?: unknown } = {}) => {
    const key = `${options.method ?? 'GET'} ${path.split('?')[0]}`;
    const handler = handlers[key];
    if (!handler) throw new Error(`Unexpected request: ${key}`);
    return handler(options);
  });
}

/** Query params of the most recent call to a path. */
function lastParams(path: string): URLSearchParams {
  const calls = saApiMock.mock.calls.filter(([p]) => String(p).split('?')[0] === path);
  const last = calls.at(-1);
  if (!last) throw new Error(`No call to ${path}`);
  return new URL(`http://x${last[0]}`).searchParams;
}

function page<T>(items: T[], extra: Partial<Paginated<T>> = {}): Paginated<T> {
  return { items, total: items.length, page: 1, page_size: 25, ...extra };
}

function company(overrides: Partial<CompanySummary> = {}): CompanySummary {
  return {
    id: COMPANY_ID,
    name: 'Acme Corp',
    slug: 'acme-corp',
    region: 'us',
    plan: 'pro',
    status: 'active',
    created_at: '2026-01-15T10:00:00Z',
    suspended_at: null,
    deleted_at: null,
    member_count: 4,
    department_count: 2,
    workflow_count: 3,
    ...overrides,
  };
}

function detail(overrides: Partial<CompanyDetail> = {}): CompanyDetail {
  return {
    ...company(),
    suspended_reason: null,
    deleted_reason: null,
    monthly_ai_cost_cap_usd: 25,
    subscription: null,
    purge_eligible_at: null,
    stats: {
      members: 4,
      departments: 2,
      workflows_total: 3,
      workflows_published: 2,
      workflows_paused: 1,
      connections_total: 5,
      runs_by_status: {},
      runs_30d_succeeded: 40,
      runs_30d_failed: 2,
      ai_tokens_month: 1500,
      ai_cost_usd_month: 1.25,
      storage_bytes: 2048,
    },
    ...overrides,
  };
}

function user(overrides: Partial<PlatformUser> = {}): PlatformUser {
  return {
    id: USER_ID,
    email: 'owner@acme.example',
    full_name: 'Olivia Owner',
    is_active: true,
    created_at: '2026-01-10T09:00:00Z',
    sessions_revoked_at: null,
    memberships: [{ tenant_id: COMPANY_ID, tenant_name: 'Acme Corp', tenant_slug: 'acme-corp', role: 'owner' }],
    ...overrides,
  };
}

function companyRoutes(detailValue: CompanyDetail): Record<string, Handler> {
  return {
    [`GET /companies/${COMPANY_ID}`]: () => detailValue,
    [`GET /companies/${COMPANY_ID}/members`]: () =>
      page([
        {
          user_id: USER_ID,
          email: 'owner@acme.example',
          full_name: 'Olivia Owner',
          role: 'owner',
          is_active: true,
          joined_at: '2026-01-10T09:00:00Z',
        },
      ]),
    [`GET /companies/${COMPANY_ID}/departments`]: () => page([]),
  };
}

function renderAt(initial: string, routes: React.ReactNode) {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false }, mutations: { retry: false } } });
  const result = render(
    <ThemeProvider>
      <TooltipProvider>
        <ToastProvider>
          <QueryClientProvider client={client}>
            <MemoryRouter initialEntries={[initial]}>
              <Routes>{routes}</Routes>
            </MemoryRouter>
          </QueryClientProvider>
        </ToastProvider>
      </TooltipProvider>
    </ThemeProvider>,
  );
  return { ...result, client };
}

beforeEach(() => {
  saApiMock.mockReset();
});
afterEach(() => cleanup());

// --------------------------------------------------------------------------- login

describe('PlatformLoginPage', () => {
  function renderLogin() {
    return renderAt(
      '/platform/login',
      <>
        <Route path="/platform/login" element={<PlatformLoginPage />} />
        <Route path="/platform" element={<div>Console home</div>} />
      </>,
    );
  }

  it('rejects an empty or malformed submit with field errors and sends nothing', async () => {
    serve({});
    const u = userEvent.setup();
    renderLogin();

    await u.click(screen.getByRole('button', { name: 'Sign in' }));
    expect(screen.getByText('Enter a valid email address.')).toBeTruthy();
    expect(screen.getByText('Password is required.')).toBeTruthy();

    await u.type(screen.getByLabelText('Email'), 'not-an-email');
    await u.type(screen.getByLabelText('Password'), 'secret');
    await u.click(screen.getByRole('button', { name: 'Sign in' }));
    expect(screen.getByText('Enter a valid email address.')).toBeTruthy();
    expect(saApiMock).not.toHaveBeenCalled();
  });

  it('sends only the encrypted envelope (never the plaintext password) and opens the console', async () => {
    serve({ 'POST /auth/login': () => ({ admin: ADMIN, expires_in: 900 }) });
    const u = userEvent.setup();
    renderLogin();

    await u.type(screen.getByLabelText('Email'), 'root@platform.example');
    await u.type(screen.getByLabelText('Password'), 'S3cret-Passw0rd!');
    await u.click(screen.getByRole('button', { name: 'Sign in' }));

    expect(await screen.findByText('Console home')).toBeTruthy();
    expect(saApiMock).toHaveBeenCalledTimes(1);
    const [path, options] = saApiMock.mock.calls[0];
    expect(path).toBe('/auth/login');
    expect(options).toEqual({ method: 'POST', body: { encrypted: 'ENCRYPTED' } });
    expect(JSON.stringify(saApiMock.mock.calls)).not.toContain('S3cret-Passw0rd!');
  });

  it.each([
    [401, 'Invalid email or password.'],
    [429, 'Too many sign-in attempts. Wait a minute and try again.'],
    [403, 'This account is not allowed to sign in right now.'],
  ])('shows the right message for a %s response and stays on the login page', async (status, message) => {
    serve({
      'POST /auth/login': () => {
        throw new ApiError(status, 'server detail');
      },
    });
    const u = userEvent.setup();
    renderLogin();

    await u.type(screen.getByLabelText('Email'), 'root@platform.example');
    await u.type(screen.getByLabelText('Password'), 'whatever');
    await u.click(screen.getByRole('button', { name: 'Sign in' }));

    expect((await screen.findByRole('alert')).textContent).toContain(message);
    expect(screen.queryByText('Console home')).toBeNull();
  });
});

// ---------------------------------------------------------------- company detail

describe('PlatformCompanyDetailPage', () => {
  function renderDetail() {
    return renderAt(
      `/platform/companies/${COMPANY_ID}`,
      <>
        <Route path="/platform/companies/:id" element={<PlatformCompanyDetailPage />} />
        <Route path="/platform/companies" element={<div>Companies list</div>} />
      </>,
    );
  }

  const buttons = (names: string[]) =>
    Object.fromEntries(names.map((n) => [n, screen.queryByRole('button', { name: n }) !== null]));

  it.each([
    ['active', { Suspend: true, Reactivate: false, 'Soft-delete': true, Restore: false, 'Delete permanently': false }],
    ['suspended', { Suspend: false, Reactivate: true, 'Soft-delete': true, Restore: false, 'Delete permanently': false }],
    ['soft_deleted', { Suspend: false, Reactivate: false, 'Soft-delete': false, Restore: true, 'Delete permanently': true }],
  ])('offers exactly the right lifecycle actions for a %s company', async (status, expected) => {
    serve(companyRoutes(detail({ status })));
    renderDetail();
    await screen.findByRole('heading', { name: 'Acme Corp' });
    expect(buttons(Object.keys(expected))).toEqual(expected);
  });

  it('suspends with a reason: confirm is locked until the reason is long enough, then posts it', async () => {
    serve({
      ...companyRoutes(detail()),
      [`POST /companies/${COMPANY_ID}/suspend`]: () => ({
        id: COMPANY_ID,
        slug: 'acme-corp',
        previous_status: 'active',
        status: 'suspended',
        paused_workflow_versions: 2,
      }),
    });
    const u = userEvent.setup();
    renderDetail();
    await screen.findByRole('heading', { name: 'Acme Corp' });

    await u.click(screen.getByRole('button', { name: 'Suspend' }));
    const dialog = screen.getByRole('dialog');
    const confirm = within(dialog).getByRole('button', { name: 'Suspend' }) as HTMLButtonElement;
    expect(confirm.disabled).toBe(true);

    await u.type(within(dialog).getByLabelText(/reason/i), 'Non-payment review');
    expect(confirm.disabled).toBe(false);
    await u.click(confirm);

    await waitFor(() => expect(screen.queryByRole('dialog')).toBeNull());
    expect(saApiMock).toHaveBeenCalledWith(`/companies/${COMPANY_ID}/suspend`, {
      method: 'POST',
      body: { reason: 'Non-payment review' },
    });
    expect(await screen.findByText('Company suspended')).toBeTruthy();
  });

  it('keeps the dialog open and shows the server refusal when the action is rejected', async () => {
    serve({
      ...companyRoutes(detail()),
      [`POST /companies/${COMPANY_ID}/suspend`]: () => {
        throw new ApiError(409, 'Cannot suspend a company that is suspended');
      },
    });
    const u = userEvent.setup();
    renderDetail();
    await screen.findByRole('heading', { name: 'Acme Corp' });

    await u.click(screen.getByRole('button', { name: 'Suspend' }));
    const dialog = screen.getByRole('dialog');
    await u.type(within(dialog).getByLabelText(/reason/i), 'Race condition');
    await u.click(within(dialog).getByRole('button', { name: 'Suspend' }));

    expect((await within(dialog).findByRole('alert')).textContent).toContain(
      'Cannot suspend a company that is suspended',
    );
    expect(screen.getByRole('dialog')).toBeTruthy();
  });

  it('reactivates without needing a reason', async () => {
    serve({
      ...companyRoutes(detail({ status: 'suspended', suspended_at: '2026-02-01T00:00:00Z', suspended_reason: 'Review' })),
      [`POST /companies/${COMPANY_ID}/reactivate`]: () => ({
        id: COMPANY_ID,
        slug: 'acme-corp',
        previous_status: 'suspended',
        status: 'active',
        paused_workflow_versions: 0,
      }),
    });
    const u = userEvent.setup();
    renderDetail();
    await screen.findByRole('heading', { name: 'Acme Corp' });
    expect(screen.getByText(/Suspended .*: Review/)).toBeTruthy();

    await u.click(screen.getByRole('button', { name: 'Reactivate' }));
    await u.click(within(screen.getByRole('dialog')).getByRole('button', { name: 'Reactivate' }));

    await waitFor(() =>
      expect(saApiMock).toHaveBeenCalledWith(`/companies/${COMPANY_ID}/reactivate`, { method: 'POST', body: undefined }),
    );
  });

  describe('permanent delete', () => {
    const deleted = detail({
      status: 'soft_deleted',
      deleted_at: '2026-01-01T00:00:00Z',
      deleted_reason: 'Closure',
      purge_eligible_at: '2026-01-02T00:00:00Z',
    });

    it('requires the slug, the exact phrase and a reason, then posts them and returns to the list', async () => {
      serve({
        ...companyRoutes(deleted),
        [`POST /companies/${COMPANY_ID}/permanent-delete`]: () => ({
          tenant_id: COMPANY_ID,
          slug: 'acme-corp',
          rows_deleted: { tenants: 1 },
          storage_objects_deleted: 3,
          storage_objects_failed: 0,
        }),
      });
      const u = userEvent.setup();
      renderDetail();
      await screen.findByRole('heading', { name: 'Acme Corp' });

      await u.click(screen.getByRole('button', { name: 'Delete permanently' }));
      const dialog = screen.getByRole('dialog');
      const confirm = within(dialog).getByRole('button', { name: 'Delete permanently' }) as HTMLButtonElement;
      expect(confirm.disabled).toBe(true);

      await u.type(within(dialog).getByLabelText('Type the company slug: acme-corp'), 'acme-corp');
      await u.type(within(dialog).getByLabelText('Type: DELETE acme-corp'), 'DELETE acme-corp');
      await u.type(within(dialog).getByLabelText(/reason/i), 'Retention elapsed');
      expect(confirm.disabled).toBe(false);
      await u.click(confirm);

      expect(await screen.findByText('Companies list')).toBeTruthy();
      expect(saApiMock).toHaveBeenCalledWith(`/companies/${COMPANY_ID}/permanent-delete`, {
        method: 'POST',
        body: {
          confirm_slug: 'acme-corp',
          confirmation_phrase: 'DELETE acme-corp',
          reason: 'Retention elapsed',
        },
      });
    });

    it('surfaces a server-side gate (e.g. a live subscription) and does not navigate away', async () => {
      serve({
        ...companyRoutes(deleted),
        [`POST /companies/${COMPANY_ID}/permanent-delete`]: () => {
          throw new ApiError(409, 'Company has an active, trialing or past-due paid subscription; cancel it first');
        },
      });
      const u = userEvent.setup();
      renderDetail();
      await screen.findByRole('heading', { name: 'Acme Corp' });

      await u.click(screen.getByRole('button', { name: 'Delete permanently' }));
      const dialog = screen.getByRole('dialog');
      await u.type(within(dialog).getByLabelText('Type the company slug: acme-corp'), 'acme-corp');
      await u.type(within(dialog).getByLabelText('Type: DELETE acme-corp'), 'DELETE acme-corp');
      await u.type(within(dialog).getByLabelText(/reason/i), 'Retention elapsed');
      await u.click(within(dialog).getByRole('button', { name: 'Delete permanently' }));

      const text = (await within(dialog).findByRole('alert')).textContent ?? '';
      expect(text).toContain('cannot be deleted right now');
      expect(text).toContain('paid subscription');
      expect(text).not.toMatch(/re-type/i);
      expect(screen.queryByText('Companies list')).toBeNull();
    });

    it('shows a different, fixable message when the server rejects the confirmation (422)', async () => {
      serve({
        ...companyRoutes(deleted),
        [`POST /companies/${COMPANY_ID}/permanent-delete`]: () => {
          throw new ApiError(422, 'Purge confirmation does not match');
        },
      });
      const u = userEvent.setup();
      renderDetail();
      await screen.findByRole('heading', { name: 'Acme Corp' });

      await u.click(screen.getByRole('button', { name: 'Delete permanently' }));
      const dialog = screen.getByRole('dialog');
      await u.type(within(dialog).getByLabelText('Type the company slug: acme-corp'), 'acme-corp');
      await u.type(within(dialog).getByLabelText('Type: DELETE acme-corp'), 'DELETE acme-corp');
      await u.type(within(dialog).getByLabelText(/reason/i), 'Retention elapsed');
      await u.click(within(dialog).getByRole('button', { name: 'Delete permanently' }));

      const text = (await within(dialog).findByRole('alert')).textContent ?? '';
      expect(text).toMatch(/re-type/i);
      expect(text).not.toContain('cannot be deleted right now');
      expect(screen.queryByText('Companies list')).toBeNull();
    });
  });
});

// ----------------------------------------------------------------- companies list

describe('PlatformCompaniesPage', () => {
  function renderList(path = '/platform/companies') {
    return renderAt(
      path,
      <>
        <Route path="/platform/companies" element={<PlatformCompaniesPage />} />
        <Route path="/platform/companies/:id" element={<div>Company page</div>} />
      </>,
    );
  }

  it('lists companies with status and links to each detail page', async () => {
    serve({
      'GET /companies': () =>
        page([company(), company({ id: 'x', name: 'Beta Labs', slug: 'beta-labs', status: 'suspended' })]),
    });
    renderList();

    const link = await screen.findByRole('link', { name: 'Acme Corp' });
    expect(link.getAttribute('href')).toBe(`/platform/companies/${COMPANY_ID}`);
    const table = within(screen.getByRole('table', { name: 'Companies' }));
    expect(table.getByText('Suspended')).toBeTruthy(); // the badge, not the filter option
    expect(table.getByText('beta-labs')).toBeTruthy();
  });

  it('sends the chosen filters to the API and resets to the first page', async () => {
    serve({ 'GET /companies': () => page([company()], { total: 60 }) });
    const u = userEvent.setup();
    renderList('/platform/companies?page=3');
    await screen.findByRole('link', { name: 'Acme Corp' });
    expect(lastParams('/companies').get('page')).toBe('3');

    await u.selectOptions(screen.getByLabelText('Status'), 'suspended');
    await waitFor(() => expect(lastParams('/companies').get('status')).toBe('suspended'));
    expect(lastParams('/companies').get('page')).toBe('1');

    await u.selectOptions(screen.getByLabelText('Plan'), 'pro');
    await waitFor(() => expect(lastParams('/companies').get('plan')).toBe('pro'));
  });

  it('debounces the search box before querying', async () => {
    serve({ 'GET /companies': () => page([company()]) });
    const u = userEvent.setup();
    renderList();
    await screen.findByRole('link', { name: 'Acme Corp' });

    await u.type(screen.getByLabelText('Search'), 'acme');
    await waitFor(() => expect(lastParams('/companies').get('q')).toBe('acme'), { timeout: 2000 });
    const withQuery = saApiMock.mock.calls.filter(([p]) => String(p).includes('q='));
    expect(withQuery.length).toBe(1); // one request for the final text, not one per keystroke
  });

  it('pages through results', async () => {
    serve({ 'GET /companies': () => page([company()], { total: 60 }) });
    const u = userEvent.setup();
    renderList();
    await screen.findByRole('link', { name: 'Acme Corp' });

    await u.click(screen.getByRole('button', { name: 'Next page' }));
    await waitFor(() => expect(lastParams('/companies').get('page')).toBe('2'));
  });

  it('shows an empty state and a retryable error state', async () => {
    serve({ 'GET /companies': () => page<CompanySummary>([]) });
    renderList();
    expect(await screen.findByText('No companies found')).toBeTruthy();
    cleanup();

    saApiMock.mockReset();
    serve({
      'GET /companies': () => {
        throw new ApiError(500, 'Server error. Please try again.');
      },
    });
    renderList();
    expect(await screen.findByRole('button', { name: /try again/i })).toBeTruthy();
  });
});

// ------------------------------------------------------------------------- users

describe('PlatformUsersPage', () => {
  function renderUsers(path = '/platform/users') {
    return renderAt(path, <Route path="/platform/users" element={<PlatformUsersPage />} />);
  }

  it('lists users and maps the filters onto API parameters', async () => {
    serve({ 'GET /users': () => page([user(), user({ id: 'u2', email: 'gone@acme.example', is_active: false })]) });
    const u = userEvent.setup();
    renderUsers();
    expect(await screen.findByRole('link', { name: 'owner@acme.example' })).toBeTruthy();
    expect(within(screen.getByRole('table', { name: 'Users' })).getByText('Disabled')).toBeTruthy();

    await u.selectOptions(screen.getByLabelText('Role'), 'admin');
    await waitFor(() => expect(lastParams('/users').get('role')).toBe('admin'));

    await u.selectOptions(screen.getByLabelText('Account'), 'false');
    await waitFor(() => expect(lastParams('/users').get('is_active')).toBe('false'));
  });

  it('applies a valid company filter from the URL and can clear it', async () => {
    serve({ 'GET /users': () => page([user()]) });
    const u = userEvent.setup();
    renderUsers(`/platform/users?company_id=${COMPANY_ID}`);
    await screen.findByRole('link', { name: 'owner@acme.example' });
    expect(lastParams('/users').get('company_id')).toBe(COMPANY_ID);

    await u.click(screen.getByRole('button', { name: 'Clear company filter' }));
    await waitFor(() => expect(lastParams('/users').get('company_id')).toBeNull());
  });

  it('ignores a malformed company id in the URL instead of forwarding it to the API', async () => {
    serve({ 'GET /users': () => page([user()]) });
    renderUsers('/platform/users?company_id=not-a-uuid%27%20OR%201=1');
    await screen.findByRole('link', { name: 'owner@acme.example' });
    expect(lastParams('/users').get('company_id')).toBeNull();
  });
});

describe('PlatformUserDetailPage', () => {
  function renderUser() {
    return renderAt(
      `/platform/users/${USER_ID}`,
      <Route path="/platform/users/:id" element={<PlatformUserDetailPage />} />,
    );
  }

  it('offers Disable for an active user and Enable for a disabled one, never both', async () => {
    serve({ [`GET /users/${USER_ID}`]: () => user() });
    renderUser();
    await screen.findByRole('heading', { name: 'Olivia Owner' });
    expect(screen.getByRole('button', { name: 'Disable' })).toBeTruthy();
    expect(screen.queryByRole('button', { name: 'Enable' })).toBeNull();
    cleanup();

    saApiMock.mockReset();
    serve({ [`GET /users/${USER_ID}`]: () => user({ is_active: false }) });
    renderUser();
    await screen.findByRole('heading', { name: 'Olivia Owner' });
    expect(screen.getByRole('button', { name: 'Enable' })).toBeTruthy();
    expect(screen.queryByRole('button', { name: 'Disable' })).toBeNull();
  });

  it('disables a user with an optional reason and shows the new state', async () => {
    serve({
      [`GET /users/${USER_ID}`]: () => user(),
      [`POST /users/${USER_ID}/disable`]: () => user({ is_active: false, sessions_revoked_at: '2026-02-01T00:00:00Z' }),
    });
    const u = userEvent.setup();
    renderUser();
    await screen.findByRole('heading', { name: 'Olivia Owner' });

    await u.click(screen.getByRole('button', { name: 'Disable' }));
    const dialog = screen.getByRole('dialog');
    await u.type(within(dialog).getByLabelText(/reason/i), 'Compromised account');
    await u.click(within(dialog).getByRole('button', { name: 'Disable user' }));

    await waitFor(() =>
      expect(saApiMock).toHaveBeenCalledWith(`/users/${USER_ID}/disable`, {
        method: 'POST',
        body: { reason: 'Compromised account' },
      }),
    );
    expect(await screen.findByText('This account is disabled and cannot sign in.')).toBeTruthy();
  });

  it('shows the server refusal when the target is protected (the platform admin)', async () => {
    serve({
      [`GET /users/${USER_ID}`]: () => user(),
      [`POST /users/${USER_ID}/revoke-sessions`]: () => {
        throw new ApiError(403, 'Platform Super Admin cannot be disabled, enabled, or modified here');
      },
    });
    const u = userEvent.setup();
    renderUser();
    await screen.findByRole('heading', { name: 'Olivia Owner' });

    await u.click(screen.getByRole('button', { name: 'Sign out everywhere' }));
    const dialog = screen.getByRole('dialog');
    await u.click(within(dialog).getByRole('button', { name: 'Sign out everywhere' }));

    expect((await within(dialog).findByRole('alert')).textContent).toContain('cannot be disabled');
  });
});

// ------------------------------------------------------------------- monitoring

describe('monitoring pages', () => {
  const overview: Overview = {
    companies_total: 12,
    companies_active: 9,
    companies_suspended: 2,
    companies_soft_deleted: 1,
    users_total: 40,
    users_active: 38,
    departments_total: 20,
    workflows_total: 30,
    workflows_published: 22,
    runs_succeeded: 500,
    runs_failed: 20,
    runs_succeeded_30d: 90,
    runs_failed_30d: 10,
    ai_tokens_month: 123456,
    ai_cost_usd_month: 4.5,
    storage_bytes: 5 * 1024 * 1024,
  };

  it('overview shows the headline numbers, the failure rate and links to problem companies', async () => {
    serve({ 'GET /overview': () => overview });
    renderAt('/platform', <Route path="/platform" element={<PlatformOverviewPage />} />);

    expect(await screen.findByText('12')).toBeTruthy();
    expect(screen.getByText('10% failure rate')).toBeTruthy();
    expect(screen.getByText('5.0 MB')).toBeTruthy();
    const links = screen.getAllByRole('link', { name: 'Review' }).map((a) => a.getAttribute('href'));
    expect(links).toEqual(['/platform/companies?status=suspended', '/platform/companies?status=soft_deleted']);
  });

  it('system health shows every probe with a readable name and status', async () => {
    const health: SystemHealth = {
      status: 'degraded',
      checked_at: '2026-12-02T10:00:00Z',
      probes: [
        { name: 'fastapi', status: 'healthy', latency_ms: 2, detail: null },
        { name: 'redis', status: 'unhealthy', latency_ms: null, detail: 'connection refused' },
        { name: 'celery', status: 'unconfigured', latency_ms: null, detail: null },
      ],
    };
    serve({ 'GET /system-health': () => health });
    renderAt('/platform/system-health', <Route path="/platform/system-health" element={<PlatformSystemHealthPage />} />);

    expect(await screen.findByText('API server')).toBeTruthy();
    expect(screen.getByText('Redis')).toBeTruthy();
    expect(screen.getByText('Background workers')).toBeTruthy();
    expect(screen.getByText('connection refused')).toBeTruthy();
    expect(screen.getByText('Unhealthy')).toBeTruthy();
    expect(screen.getAllByText('Degraded').length).toBeGreaterThan(0);
  });

  it('security logs show entries (details collapsed) and pass filters through', async () => {
    const entry: SecurityLog = {
      id: 'l1',
      created_at: '2026-12-02T09:00:00Z',
      action: 'superadmin.company_suspended',
      outcome: 'succeeded',
      actor_email: 'root@platform.example',
      target_type: 'company',
      target_id: COMPANY_ID,
      ip_address: '203.0.113.9',
      details: { reason: 'Non-payment review' },
    };
    serve({ 'GET /security-logs': () => page([entry]) });
    const u = userEvent.setup();
    renderAt('/platform/security-logs', <Route path="/platform/security-logs" element={<PlatformSecurityLogsPage />} />);

    expect(await screen.findByText('superadmin.company_suspended')).toBeTruthy();
    expect(screen.getByText('203.0.113.9')).toBeTruthy();
    expect(screen.getByText(/Non-payment review/)).toBeTruthy();

    await u.selectOptions(screen.getByLabelText('Outcome'), 'failed');
    await waitFor(() => expect(lastParams('/security-logs').get('outcome')).toBe('failed'));
  });

  it('supports filtering by partial outcome and target_id', async () => {
    serve({ 'GET /security-logs': () => page([]) });
    const u = userEvent.setup();
    renderAt('/platform/security-logs', <Route path="/platform/security-logs" element={<PlatformSecurityLogsPage />} />);

    await u.selectOptions(screen.getByLabelText('Outcome'), 'partial');
    await waitFor(() => expect(lastParams('/security-logs').get('outcome')).toBe('partial'));

    await u.type(screen.getByLabelText('Target ID'), COMPANY_ID);
    await waitFor(() => expect(lastParams('/security-logs').get('target_id')).toBe(COMPANY_ID));
  });
});

// ------------------------------------------------------------------------ shell

describe('PlatformShell', () => {
  function renderShell() {
    return renderAt(
      '/platform',
      <>
        <Route path="/platform/login" element={<div>Login page</div>} />
        <Route path="/platform" element={<PlatformShell />}>
          <Route index element={<div>Overview content</div>} />
        </Route>
      </>,
    );
  }

  it('marks itself as the platform console and shows who is signed in', async () => {
    serve({ 'GET /auth/me': () => ADMIN });
    renderShell();

    expect(await screen.findByText('root@platform.example')).toBeTruthy();
    expect(screen.getAllByText(/platform admin/i).length).toBeGreaterThan(0);
    const nav = screen.getAllByRole('navigation', { name: 'Platform' })[0];
    const labels = within(nav)
      .getAllByRole('link')
      .map((a) => a.textContent);
    expect(labels).toEqual([
      'Overview',
      'Alerts',
      'Companies',
      'Users',
      'Workflows',
      'Operations',
      'AI usage',
      'Integrations',
      'System health',
      'Security logs',
      'Security',
    ]);
  });

  it('signs out through the API and returns to the login page', async () => {
    serve({ 'GET /auth/me': () => ADMIN, 'POST /auth/logout': () => undefined });
    const u = userEvent.setup();
    renderShell();
    await screen.findByText('root@platform.example');

    await u.click(screen.getByRole('button', { name: 'Sign out' }));

    expect(await screen.findByText('Login page')).toBeTruthy();
    expect(saApiMock).toHaveBeenCalledWith('/auth/logout', { method: 'POST' });
  });

  it('drops every cached platform response on sign-out so the next session never sees it', async () => {
    serve({ 'GET /auth/me': () => ADMIN, 'POST /auth/logout': () => undefined });
    const u = userEvent.setup();
    const { client } = renderShell();
    await screen.findByText('root@platform.example');
    client.setQueryData(['sa', 'companies', { page: 1 }], page([company()]));
    client.setQueryData(['sa', 'user', USER_ID], user());
    client.setQueryData(['me'], { id: 'tenant-user' }); // the tenant session is not ours to clear

    await u.click(screen.getByRole('button', { name: 'Sign out' }));
    await screen.findByText('Login page');

    expect(client.getQueryCache().findAll({ queryKey: ['sa'] })).toHaveLength(0);
    expect(client.getQueryData(['me'])).toEqual({ id: 'tenant-user' });
  });

  it('still returns to the login page when the logout request itself fails', async () => {
    serve({
      'GET /auth/me': () => ADMIN,
      'POST /auth/logout': () => {
        throw new TypeError('offline');
      },
    });
    const u = userEvent.setup();
    const { client } = renderShell();
    await screen.findByText('root@platform.example');
    client.setQueryData(['sa', 'overview'], { companies_total: 1 });

    await u.click(screen.getByRole('button', { name: 'Sign out' }));
    expect(await screen.findByText('Login page')).toBeTruthy();
    expect(client.getQueryCache().findAll({ queryKey: ['sa'] })).toHaveLength(0); // cleared even on failure
  });
});
