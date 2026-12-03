import { getTenantId } from './tenant';

const BASE = '';

export class ApiError extends Error {
  readonly status: number;

  constructor(status: number, message: string) {
    super(message);
    this.name = 'ApiError';
    this.status = status;
  }
}

type Json = Record<string, unknown> | unknown[];

export interface ApiOptions {
  method?: 'GET' | 'POST' | 'PATCH' | 'PUT' | 'DELETE';
  body?: Json | FormData;
  tenantId?: string;
}

function send(path: string, { method = 'GET', body, tenantId }: ApiOptions): Promise<Response> {
  // X-Requested-With satisfies the backend CSRF check when a browser omits Origin/Referer (F1-13).
  const headers = new Headers({ Accept: 'application/json', 'X-Requested-With': 'XMLHttpRequest' });
  const isFormData = typeof FormData !== 'undefined' && body instanceof FormData;
  if (body !== undefined && !isFormData) headers.set('Content-Type', 'application/json');
  const tenant = tenantId ?? getTenantId();
  if (tenant) headers.set('X-Tenant-ID', tenant);
  return fetch(`${BASE}${path}`, {
    method,
    headers,
    credentials: 'include',
    body: body === undefined ? undefined : isFormData ? body : JSON.stringify(body),
  });
}

export async function readError(res: Response): Promise<string> {
  try {
    const data: unknown = await res.json();
    if (data && typeof data === 'object' && 'detail' in data) {
      const detail = (data as { detail: unknown }).detail;
      if (typeof detail === 'string') return detail;
      if (Array.isArray(detail) && detail.length > 0) {
        const first = detail[0] as { loc?: unknown[]; msg?: string };
        const field = Array.isArray(first.loc)
          ? first.loc.filter((part) => part !== 'body').join('.')
          : '';
        const msg = first.msg ?? 'invalid value';
        return field ? `${field}: ${msg}` : msg;
      }
    }
  } catch {
  }
  return res.status >= 500 ? 'Server error. Please try again.' : `Request failed (${res.status})`;
}

let refreshInFlight: Promise<boolean> | null = null;

function refreshSession(): Promise<boolean> {
  refreshInFlight ??= fetch(`${BASE}/auth/refresh`, {
    method: 'POST',
    credentials: 'include',
    headers: { 'X-Requested-With': 'XMLHttpRequest' },
  })
    .then((res) => res.ok)
    .catch(() => false)
    .finally(() => {
      refreshInFlight = null;
    });
  return refreshInFlight;
}

export async function api<T = unknown>(path: string, options: ApiOptions = {}): Promise<T> {
  let res = await send(path, options);
  if (res.status === 401 && !path.startsWith('/auth/') && (await refreshSession())) {
    res = await send(path, options);
  }
  if (!res.ok) throw new ApiError(res.status, await readError(res));
  if (res.status === 204) return undefined as T;
  return (await res.json()) as T;
}

export function getErrorMessage(error: unknown): string {
  if (error instanceof ApiError) return error.message;
  if (error instanceof TypeError) return 'Cannot reach the server. Check your connection.';
  return 'Something went wrong. Please try again.';
}

export function isSafeRelativePath(value: unknown): value is string {
  return (
    typeof value === 'string' &&
    value.startsWith('/') &&
    !value.startsWith('//') &&
    !value.startsWith('/\\')
  );
}

export function resolveSafeRedirect(state: unknown, search = ''): string {
  const stateFrom = (state as { from?: unknown } | null)?.from;
  if (isSafeRelativePath(stateFrom)) return stateFrom;
  if (search) {
    const queryFrom = new URLSearchParams(search).get('from');
    if (isSafeRelativePath(queryFrom)) return queryFrom;
  }
  return '/';
}
