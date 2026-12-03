import { ApiError } from './api';

/**
 * Which session query to re-check after a 401, or null when nothing should be invalidated.
 * The tenant app and the platform (Super Admin) portal have separate sessions and separate cookies,
 * so a 401 in one must never refetch the other, and a failing session probe must not loop.
 */
export function sessionKeyAfterUnauthorized(
  error: unknown,
  queryKey: readonly unknown[],
): readonly string[] | null {
  if (!(error instanceof ApiError) || error.status !== 401) return null;
  if (queryKey[0] === 'sa') return queryKey[1] === 'me' ? null : ['sa', 'me'];
  return queryKey[0] === 'me' ? null : ['me'];
}
