import { describe, expect, it } from 'vitest';
import { ApiError } from './api';
import { sessionKeyAfterUnauthorized } from './queryErrors';

const unauthorized = new ApiError(401, 'expired');

describe('sessionKeyAfterUnauthorized', () => {
  it('re-checks the tenant session after a tenant query 401s', () => {
    expect(sessionKeyAfterUnauthorized(unauthorized, ['departments'])).toEqual(['me']);
  });

  it('re-checks the platform session after a platform query 401s', () => {
    expect(sessionKeyAfterUnauthorized(unauthorized, ['sa', 'companies', { page: 1 }])).toEqual(['sa', 'me']);
  });

  it('never loops: the session probes themselves do not invalidate anything', () => {
    expect(sessionKeyAfterUnauthorized(unauthorized, ['me'])).toBeNull();
    expect(sessionKeyAfterUnauthorized(unauthorized, ['sa', 'me'])).toBeNull();
  });

  it('keeps the two sessions apart: a platform 401 never refetches the tenant session and vice versa', () => {
    expect(sessionKeyAfterUnauthorized(unauthorized, ['sa', 'overview'])).not.toEqual(['me']);
    expect(sessionKeyAfterUnauthorized(unauthorized, ['members'])).not.toEqual(['sa', 'me']);
  });

  it('ignores everything that is not a 401', () => {
    expect(sessionKeyAfterUnauthorized(new ApiError(403, 'no'), ['sa', 'companies'])).toBeNull();
    expect(sessionKeyAfterUnauthorized(new ApiError(500, 'boom'), ['departments'])).toBeNull();
    expect(sessionKeyAfterUnauthorized(new Error('network'), ['departments'])).toBeNull();
    expect(sessionKeyAfterUnauthorized(undefined, [])).toBeNull();
  });
});
