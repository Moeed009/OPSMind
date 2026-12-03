import { afterEach, describe, expect, it, vi } from 'vitest';
import { ApiError } from './api';
import { loginErrorMessage, resolvePlatformRedirect, saApi, toQuery } from './saApi';

function json(body: unknown, status = 200): Response {
  return new Response(JSON.stringify(body), { status, headers: { 'Content-Type': 'application/json' } });
}

type Call = [string, RequestInit];
const callsOf = (fetchMock: ReturnType<typeof vi.fn>) => fetchMock.mock.calls as Call[];

afterEach(() => {
  vi.unstubAllGlobals();
});

describe('saApi request shape', () => {
  it('prefixes /superadmin, sends cookies and the CSRF header, and never a tenant header', async () => {
    const fetchMock = vi.fn().mockResolvedValue(json({ ok: true }));
    vi.stubGlobal('fetch', fetchMock);
    // A tenant id is stored for the tenant app; the platform client must ignore it.
    vi.stubGlobal('localStorage', { getItem: () => 'tenant-123', setItem: () => undefined, removeItem: () => undefined });

    await expect(saApi('/overview')).resolves.toEqual({ ok: true });

    const [url, init] = callsOf(fetchMock)[0];
    expect(url).toBe('/superadmin/overview');
    expect(init.credentials).toBe('include');
    const headers = new Headers(init.headers);
    expect(headers.get('X-Requested-With')).toBe('XMLHttpRequest');
    expect(headers.get('X-Tenant-ID')).toBeNull();
  });

  it('sends a JSON body with a content type, and nothing without one', async () => {
    const fetchMock = vi.fn().mockImplementation(() => Promise.resolve(json({})));
    vi.stubGlobal('fetch', fetchMock);

    await saApi('/companies/1/suspend', { method: 'POST', body: { reason: 'Non-payment' } });
    await saApi('/companies/1/restore', { method: 'POST' });

    const [, withBody] = callsOf(fetchMock)[0];
    expect(withBody.method).toBe('POST');
    expect(withBody.body).toBe(JSON.stringify({ reason: 'Non-payment' }));
    expect(new Headers(withBody.headers).get('Content-Type')).toBe('application/json');
    const [, withoutBody] = callsOf(fetchMock)[1];
    expect(withoutBody.body).toBeUndefined();
    expect(new Headers(withoutBody.headers).get('Content-Type')).toBeNull();
  });

  it('returns undefined for 204 and throws ApiError with the server detail otherwise', async () => {
    vi.stubGlobal('fetch', vi.fn().mockResolvedValueOnce(new Response(null, { status: 204 })));
    await expect(saApi('/auth/logout', { method: 'POST' })).resolves.toBeUndefined();

    vi.stubGlobal('fetch', vi.fn().mockResolvedValue(json({ detail: 'Company must be soft-deleted' }, 409)));
    await expect(saApi('/companies/1/permanent-delete', { method: 'POST' })).rejects.toMatchObject({
      name: 'ApiError',
      status: 409,
      message: 'Company must be soft-deleted',
    });
  });
});

describe('saApi silent refresh', () => {
  it('refreshes once on 401 and replays the original request', async () => {
    const fetchMock = vi
      .fn()
      .mockResolvedValueOnce(json({ detail: 'expired' }, 401))
      .mockResolvedValueOnce(json({ admin: {}, expires_in: 900 }))
      .mockResolvedValueOnce(json({ items: [] }));
    vi.stubGlobal('fetch', fetchMock);

    await expect(saApi('/companies')).resolves.toEqual({ items: [] });

    const urls = callsOf(fetchMock).map(([url]) => url);
    expect(urls).toEqual(['/superadmin/companies', '/superadmin/auth/refresh', '/superadmin/companies']);
    expect(callsOf(fetchMock)[1][1].method).toBe('POST');
  });

  it('gives up with a 401 when the refresh fails (no retry loop)', async () => {
    const fetchMock = vi
      .fn()
      .mockResolvedValueOnce(json({ detail: 'expired' }, 401))
      .mockResolvedValueOnce(json({ detail: 'nope' }, 401));
    vi.stubGlobal('fetch', fetchMock);

    await expect(saApi('/users')).rejects.toMatchObject({ status: 401 });
    expect(fetchMock).toHaveBeenCalledTimes(2);
  });

  it('waits and replays the request when another tab already rotated the session (409)', async () => {
    vi.useFakeTimers();
    try {
      const fetchMock = vi
        .fn()
        .mockResolvedValueOnce(json({ detail: 'expired' }, 401))
        .mockResolvedValueOnce(json({ detail: 'already completed' }, 409))
        .mockResolvedValueOnce(json({ items: [] }));
      vi.stubGlobal('fetch', fetchMock);

      const result = saApi('/companies');
      const settled = expect(result).resolves.toEqual({ items: [] });
      await vi.advanceTimersByTimeAsync(900);
      expect(fetchMock).toHaveBeenCalledTimes(2);
      await vi.advanceTimersByTimeAsync(200);
      await settled;
      expect(callsOf(fetchMock).map(([url]) => url)).toEqual([
        '/superadmin/companies',
        '/superadmin/auth/refresh',
        '/superadmin/companies',
      ]);
    } finally {
      vi.useRealTimers();
    }
  });

  it('treats a network error during refresh as a failed refresh', async () => {
    const fetchMock = vi
      .fn()
      .mockResolvedValueOnce(json({ detail: 'expired' }, 401))
      .mockRejectedValueOnce(new TypeError('offline'));
    vi.stubGlobal('fetch', fetchMock);

    await expect(saApi('/overview')).rejects.toMatchObject({ status: 401 });
  });

  it('reports a provider outage during refresh instead of ending the session', async () => {
    vi.stubGlobal(
      'fetch',
      vi
        .fn()
        .mockResolvedValueOnce(json({ detail: 'expired' }, 401))
        .mockResolvedValueOnce(json({ detail: 'provider down' }, 503)),
    );

    await expect(saApi('/auth/me')).rejects.toMatchObject({ status: 503, message: 'provider down' });
  });

  it.each(['/auth/login', '/auth/refresh', '/auth/logout'])('never tries to refresh for %s', async (path) => {
    const fetchMock = vi.fn().mockResolvedValue(json({ detail: 'Invalid' }, 401));
    vi.stubGlobal('fetch', fetchMock);

    await expect(saApi(path, { method: 'POST' })).rejects.toBeInstanceOf(ApiError);
    expect(fetchMock).toHaveBeenCalledTimes(1);
  });

  it('does refresh for /auth/me so a page reload with an expired access token recovers', async () => {
    const fetchMock = vi
      .fn()
      .mockResolvedValueOnce(json({ detail: 'expired' }, 401))
      .mockResolvedValueOnce(json({}))
      .mockResolvedValueOnce(json({ id: 'a', email: 'root@example.com' }));
    vi.stubGlobal('fetch', fetchMock);

    await expect(saApi('/auth/me')).resolves.toMatchObject({ email: 'root@example.com' });
    expect(callsOf(fetchMock).map(([url]) => url)).toContain('/superadmin/auth/refresh');
  });

  it('shares one refresh between concurrent 401s', async () => {
    let refreshCalls = 0;
    const fetchMock = vi.fn(async (url: string) => {
      if (url === '/superadmin/auth/refresh') {
        refreshCalls += 1;
        return json({});
      }
      const seen = fetchMock.mock.calls.filter(([u]) => u === url).length;
      return seen === 1 ? json({ detail: 'expired' }, 401) : json({ ok: url });
    });
    vi.stubGlobal('fetch', fetchMock);

    const [a, b] = await Promise.all([saApi('/overview'), saApi('/users')]);

    expect(a).toEqual({ ok: '/superadmin/overview' });
    expect(b).toEqual({ ok: '/superadmin/users' });
    expect(refreshCalls).toBe(1);
  });
});

describe('toQuery', () => {
  it('drops undefined, null and empty values and encodes the rest', () => {
    expect(toQuery({ page: 2, q: 'a b&c', status: '', plan: undefined, active: null, ok: false })).toBe(
      '?page=2&q=a+b%26c&ok=false',
    );
    expect(toQuery({})).toBe('');
    expect(toQuery({ q: undefined })).toBe('');
  });
});

describe('resolvePlatformRedirect', () => {
  const go = (from: unknown) => resolvePlatformRedirect({ from });

  it('keeps same-site platform pages', () => {
    expect(go('/platform')).toBe('/platform');
    expect(go('/platform/companies')).toBe('/platform/companies');
    expect(go('/platform/companies/abc?tab=members')).toBe('/platform/companies/abc?tab=members');
    expect(go('/platform?x=1')).toBe('/platform?x=1');
  });

  it.each([
    ['tenant page', '/departments'],
    ['site root', '/'],
    ['protocol-relative', '//evil.example/platform'],
    ['absolute url', 'https://evil.example/platform'],
    ['login page (loop)', '/platform/login'],
    ['look-alike prefix', '/platformx'],
    ['double slash inside', '/platform//evil.example'],
    ['backslash trick', '/platform/\\evil.example'],
    ['control character', '/platform/a\nb'],
    ['not a string', 42],
    ['missing', undefined],
  ])('falls back to /platform for %s', (_label, from) => {
    expect(go(from)).toBe('/platform');
  });

  it('falls back when there is no router state at all', () => {
    expect(resolvePlatformRedirect(null)).toBe('/platform');
    expect(resolvePlatformRedirect(undefined)).toBe('/platform');
  });
});

describe('loginErrorMessage', () => {
  it('maps server statuses to operator-friendly text without blaming credentials for payload errors', () => {
    expect(loginErrorMessage(new ApiError(401, 'x'))).toBe('Invalid email or password.');
    expect(loginErrorMessage(new ApiError(429, 'x'))).toMatch(/too many/i);
    expect(loginErrorMessage(new ApiError(403, 'x'))).toMatch(/not allowed/i);
    expect(loginErrorMessage(new ApiError(503, 'x'))).toMatch(/unavailable/i);
    // 400 = undecryptable payload (e.g. rotated server key): show the real reason, not "wrong password".
    expect(loginErrorMessage(new ApiError(400, 'Invalid encrypted authentication payload'))).toBe(
      'Invalid encrypted authentication payload',
    );
    expect(loginErrorMessage(new TypeError('Failed to fetch'))).toMatch(/cannot reach/i);
    expect(loginErrorMessage(new Error('boom'))).toMatch(/try again/i);
  });
});
