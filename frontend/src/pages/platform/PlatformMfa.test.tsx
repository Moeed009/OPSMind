// @vitest-environment jsdom
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { cleanup, render, screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import type { ReactElement } from 'react';
import { MemoryRouter, Route, Routes } from 'react-router-dom';
import { afterEach, describe, expect, it, vi } from 'vitest';
import { ThemeProvider } from '../../lib/theme';
import PlatformLoginPage from './PlatformLoginPage';
import PlatformMfaSetupPage from './PlatformMfaSetupPage';
import PlatformSecurityPage from './PlatformSecurityPage';

vi.mock('../../lib/payloadCrypto', () => ({
  encryptAuthPayload: vi.fn(async (data: unknown) => `ENC:${JSON.stringify(data)}`),
}));

const ADMIN = {
  id: '00000000-0000-0000-0000-000000000001',
  email: 'root@opsmind.io',
  full_name: 'Root Admin',
  last_login_at: '2026-12-03T10:00:00Z',
  mfa_enabled: true,
  mfa_required: true,
  mfa_enrollment_required: false,
  recovery_codes_remaining: 8,
};

const RECOVERY_CODES = Array.from({ length: 10 }, (_, i) => `ABCD-EFGH-JKLM-000${i}`);

type Handler = (url: URL, init?: RequestInit) => Response | Promise<Response>;

function json(body: unknown, status = 200): Response {
  return new Response(JSON.stringify(body), { status, headers: { 'Content-Type': 'application/json' } });
}

function serve(routes: Record<string, Handler>) {
  const calls: Array<{ method: string; path: string; body: unknown }> = [];
  const fn = vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
    const raw = typeof input === 'string' ? input : input.toString();
    const url = new URL(raw, 'http://localhost');
    const method = (init?.method ?? 'GET').toUpperCase();
    const path = url.pathname.replace(/^\/superadmin/, '');
    const body = typeof init?.body === 'string' ? JSON.parse(init.body) : undefined;
    calls.push({ method, path, body });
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
      <QueryClientProvider client={qc}>
        <MemoryRouter initialEntries={[initial]}>
          <Routes>
            {element}
            <Route path="/platform" element={<div>Platform Home</div>} />
            <Route path="/platform/mfa-setup" element={<PlatformMfaSetupPage />} />
            <Route path="/platform/security" element={<PlatformSecurityPage />} />
          </Routes>
        </MemoryRouter>
      </QueryClientProvider>
    </ThemeProvider>,
  );
}

afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
  vi.clearAllMocks();
});

describe('Platform MFA flows', () => {
  it('completes 2-step MFA verification on /platform/login', async () => {
    const { calls } = serve({
      'POST /auth/login': () =>
        json({ mfa_required: true, mfa_enrollment_required: false, admin: null, expires_in: 300 }),
      'POST /auth/mfa/verify': () =>
        json({ mfa_required: false, mfa_enrollment_required: false, admin: ADMIN, expires_in: 1200 }),
    });
    const u = userEvent.setup();
    renderAt('/platform/login', <Route path="/platform/login" element={<PlatformLoginPage />} />);

    await u.type(screen.getByLabelText('Email'), 'root@opsmind.io');
    await u.type(screen.getByLabelText('Password'), 'StrongPassword!123');
    await u.click(screen.getByRole('button', { name: /Sign in/i }));

    await screen.findByLabelText(/Verification code/i);
    await u.type(screen.getByLabelText(/Verification code/i), '123456');
    await u.click(screen.getByRole('button', { name: /Verify/i }));

    await screen.findByText('Platform Home');
    expect(calls.some((c) => c.path === '/auth/mfa/verify' && (c.body as { code?: string })?.code === '123456')).toBe(
      true,
    );
  });

  it('sets up MFA (otpauth URI + manual key, no QR), confirms code, and gates continue on saving recovery codes', async () => {
    serve({
      'GET /auth/me': () => json({ ...ADMIN, mfa_enabled: false, mfa_enrollment_required: true, recovery_codes_remaining: 0 }),
      'POST /auth/mfa/setup': () =>
        json({
          otpauth_uri: 'otpauth://totp/OpsMind%20Platform:root%40opsmind.io?secret=JBSWY3DPEHPK3PXP&issuer=OpsMind%20Platform',
          manual_key: 'JBSWY3DPEHPK3PXP',
          issuer: 'OpsMind Platform',
          account: 'root@opsmind.io',
        }),
      'POST /auth/mfa/confirm': () =>
        json({ admin: { ...ADMIN, mfa_enabled: true, recovery_codes_remaining: 10 }, expires_in: 1200, recovery_codes: RECOVERY_CODES }),
    });
    const u = userEvent.setup();
    renderAt('/platform/mfa-setup', <Route path="/platform/mfa-setup" element={<PlatformMfaSetupPage />} />);

    await screen.findByText('JBSWY3DPEHPK3PXP');
    expect(screen.getByText(/otpauth:\/\/totp\//)).toBeTruthy();

    await u.type(screen.getByLabelText(/6-digit code/i), '654321');
    await u.click(screen.getByRole('button', { name: /Enable MFA/i }));

    await screen.findByText('ABCD-EFGH-JKLM-0000');
    const continueBtn = screen.getByRole('button', { name: /Continue to console/i }) as HTMLButtonElement;
    expect(continueBtn.disabled).toBe(true);

    await u.click(screen.getByLabelText(/I saved these/i));
    expect(continueBtn.disabled).toBe(false);
    await u.click(continueBtn);
    await screen.findByText('Platform Home');
  });

  it('displays remaining recovery codes and regenerates them after TOTP verification on /platform/security', async () => {
    const { calls } = serve({
      'GET /auth/me': () => json(ADMIN),
      'GET /auth/sessions': () => json({ items: [], total: 0, page: 1, page_size: 25, other_active_count: 0 }),
      'POST /auth/mfa/recovery-codes/regenerate': () =>
        json({ recovery_codes: RECOVERY_CODES, recovery_codes_remaining: 10 }),
    });
    const u = userEvent.setup();
    renderAt('/platform/security', <Route path="/platform/security" element={<PlatformSecurityPage />} />);

    await screen.findByText(/8 of 10 remaining/i);
    await u.click(screen.getByRole('button', { name: /Regenerate recovery codes/i }));
    await u.type(screen.getByLabelText(/Authenticator code/i), '777888');
    await u.click(screen.getByRole('button', { name: /Confirm regenerate/i }));

    await screen.findByText('ABCD-EFGH-JKLM-0000');
    await waitFor(() =>
      expect(
        calls.some(
          (c) => c.path === '/auth/mfa/recovery-codes/regenerate' && (c.body as { code?: string })?.code === '777888',
        ),
      ).toBe(true),
    );
  });

  it('lists Super Admin sessions, revokes one session with reason, and revokes all other sessions', async () => {
    const sessions = [
      {
        sid: '11111111-1111-1111-1111-111111111111',
        ip_address: '198.51.100.1',
        user_agent: 'Chrome/130 Current',
        mfa: true,
        is_current: true,
        is_enrollment_only: false,
        is_expired: false,
        created_at: '2026-12-03T10:00:00Z',
        last_seen_at: '2026-12-03T10:05:00Z',
        expires_at: '2026-12-03T22:00:00Z',
        revoked_at: null,
        revoked_reason: null,
      },
      {
        sid: '22222222-2222-2222-2222-222222222222',
        ip_address: '203.0.113.42',
        user_agent: 'Firefox/131 Laptop',
        mfa: true,
        is_current: false,
        is_enrollment_only: false,
        is_expired: false,
        created_at: '2026-12-03T09:00:00Z',
        last_seen_at: '2026-12-03T09:30:00Z',
        expires_at: '2026-12-03T21:00:00Z',
        revoked_at: null,
        revoked_reason: null,
      },
    ];
    const { calls } = serve({
      'GET /auth/me': () => json(ADMIN),
      'GET /auth/sessions': () => json({ items: sessions, total: 2, page: 1, page_size: 25, other_active_count: 1 }),
      'POST /auth/sessions/22222222-2222-2222-2222-222222222222/revoke': () =>
        json({ ...sessions[1], revoked_at: '2026-12-03T10:10:00Z', revoked_reason: 'Lost laptop' }),
      'POST /auth/sessions/revoke-all': () => json({ revoked_count: 1 }),
    });
    const u = userEvent.setup();
    renderAt('/platform/security', <Route path="/platform/security" element={<PlatformSecurityPage />} />);

    await screen.findByText(/Firefox\/131 Laptop/i);
    expect(screen.getByText(/Current session/i)).toBeTruthy();

    // Per-session revoke with required reason
    await u.click(screen.getByRole('button', { name: /^Revoke$/i }));
    await u.type(screen.getByLabelText(/Reason/i), 'Lost laptop');
    await u.click(screen.getByRole('button', { name: /Revoke session/i }));

    await waitFor(() =>
      expect(
        calls.some(
          (c) =>
            c.path === '/auth/sessions/22222222-2222-2222-2222-222222222222/revoke' &&
            (c.body as { reason?: string })?.reason === 'Lost laptop',
        ),
      ).toBe(true),
    );

    // Revoke all other sessions with required reason
    await u.click(screen.getByRole('button', { name: /Revoke all other sessions/i }));
    await u.type(screen.getByLabelText(/Reason/i), 'Routine cleanup');
    await u.click(screen.getByRole('button', { name: /Confirm revoke all/i }));

    await waitFor(() =>
      expect(
        calls.some(
          (c) =>
            c.path === '/auth/sessions/revoke-all' &&
            (c.body as { reason?: string; keep_current?: boolean })?.reason === 'Routine cleanup' &&
            (c.body as { keep_current?: boolean })?.keep_current === true,
        ),
      ).toBe(true),
    );
  });

  it('marks expired sessions without a Revoke button and counts other active sessions on every page', async () => {
    const expired = {
      sid: '33333333-3333-3333-3333-333333333333',
      ip_address: '203.0.113.9',
      user_agent: 'Old Laptop',
      mfa: true,
      is_current: false,
      is_enrollment_only: false,
      is_expired: true,
      created_at: '2026-12-01T09:00:00Z',
      last_seen_at: null,
      expires_at: '2026-12-01T21:00:00Z',
      revoked_at: null,
      revoked_reason: null,
    };
    serve({
      'GET /auth/me': () => json(ADMIN),
      'GET /auth/sessions': () =>
        json({ items: [expired], total: 30, page: 1, page_size: 25, other_active_count: 1 }),
    });
    renderAt('/platform/security', <Route path="/platform/security" element={<PlatformSecurityPage />} />);

    await screen.findByText('Old Laptop');
    expect(screen.getByText('Expired')).toBeTruthy();
    expect(screen.queryByRole('button', { name: /^Revoke$/i })).toBeNull();
    expect(screen.getByRole('button', { name: /Revoke all other sessions/i })).toBeTruthy();
  });
});
