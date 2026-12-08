import { ApiError, readError } from './api';

const SA_BASE = `${(import.meta.env.VITE_API_URL ?? '').replace(/\/+$/, '')}/superadmin`;

const NO_REFRESH_PATHS: ReadonlySet<string> = new Set([
  '/auth/login',
  '/auth/refresh',
  '/auth/logout',
  '/auth/mfa/verify',
]);

type Json = Record<string, unknown> | unknown[];

export interface SaApiOptions {
  method?: 'GET' | 'POST';
  body?: Json;
}

function send(path: string, { method = 'GET', body }: SaApiOptions): Promise<Response> {
  const headers = new Headers({ Accept: 'application/json', 'X-Requested-With': 'XMLHttpRequest' });
  if (body !== undefined) headers.set('Content-Type', 'application/json');
  return fetch(`${SA_BASE}${path}`, {
    method,
    headers,
    credentials: 'include',
    body: body === undefined ? undefined : JSON.stringify(body),
  });
}

const PARALLEL_REFRESH_WAIT_MS = 1000;

let refreshInFlight: Promise<boolean> | null = null;

function refreshSession(): Promise<boolean> {
  refreshInFlight ??= send('/auth/refresh', { method: 'POST' })
    .then(
      async (res) => {
        if (res.status === 409) {
          await new Promise((resolve) => setTimeout(resolve, PARALLEL_REFRESH_WAIT_MS));
          return true;
        }
        if (res.status >= 500) throw new ApiError(res.status, await readError(res));
        return res.ok;
      },
      () => false,
    )
    .finally(() => {
      refreshInFlight = null;
    });
  return refreshInFlight;
}

export async function saApi<T = unknown>(path: string, options: SaApiOptions = {}): Promise<T> {
  let res = await send(path, options);
  if (res.status === 401 && !NO_REFRESH_PATHS.has(path) && (await refreshSession())) {
    res = await send(path, options);
  }
  if (!res.ok) throw new ApiError(res.status, await readError(res));
  if (res.status === 204) return undefined as T;
  return (await res.json()) as T;
}

export function toQuery(params: Record<string, string | number | boolean | null | undefined>): string {
  const search = new URLSearchParams();
  for (const [key, value] of Object.entries(params)) {
    if (value === undefined || value === null || value === '') continue;
    search.set(key, String(value));
  }
  const qs = search.toString();
  return qs ? `?${qs}` : '';
}

export const PLATFORM_HOME = '/platform';
export const PLATFORM_LOGIN = '/platform/login';

export function resolvePlatformRedirect(state: unknown): string {
  const from = (state as { from?: unknown } | null)?.from;
  if (
    typeof from === 'string' &&
    (from === PLATFORM_HOME || from.startsWith(`${PLATFORM_HOME}/`) || from.startsWith(`${PLATFORM_HOME}?`)) &&
    !from.startsWith(PLATFORM_LOGIN) &&
    !from.includes('//') &&
    !from.includes(String.fromCharCode(92)) &&
    !Array.from(from).some((ch) => ch.charCodeAt(0) < 32)
  ) {
    return from;
  }
  return PLATFORM_HOME;
}

export function loginErrorMessage(error: unknown): string {
  if (error instanceof ApiError) {
    if (error.status === 429) return 'Too many sign-in attempts. Wait a minute and try again.';
    if (error.status === 401) return 'Invalid email or password.';
    if (error.status === 403) return 'This account is not allowed to sign in right now.';
    if (error.status >= 500) return 'The platform API is unavailable. Try again shortly.';
    return error.message;
  }
  if (error instanceof TypeError) return 'Cannot reach the server. Check your connection.';
  return 'Could not sign in. Please try again.';
}
