import { ApiError } from './api';

export function sessionKeyAfterUnauthorized(
  error: unknown,
  queryKey: readonly unknown[],
): readonly string[] | null {
  if (!(error instanceof ApiError) || error.status !== 401) return null;
  if (queryKey[0] === 'sa') return queryKey[1] === 'me' ? null : ['sa', 'me'];
  return queryKey[0] === 'me' ? null : ['me'];
}
