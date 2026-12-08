import { describe, expect, it } from 'vitest';
import { ApiError } from './api';
import {
  companyActionsFor,
  formatBytes,
  formatNumber,
  formatPercent,
  formatUsd,
  humanize,
  isPurgeEligible,
  isReasonValid,
  localToIso,
  parsePage,
  purgeErrorMessage,
  purgePhrase,
  toneFor,
} from './saFormat';

describe('companyActionsFor (which lifecycle buttons the UI offers)', () => {
  it('active: suspend and soft-delete only', () => {
    expect(companyActionsFor('active')).toEqual({
      suspend: true,
      reactivate: false,
      softDelete: true,
      restore: false,
      permanentDelete: false,
    });
  });

  it('suspended: reactivate and soft-delete, never suspend again', () => {
    expect(companyActionsFor('suspended')).toEqual({
      suspend: false,
      reactivate: true,
      softDelete: true,
      restore: false,
      permanentDelete: false,
    });
  });

  it('soft_deleted: restore and permanent delete only', () => {
    expect(companyActionsFor('soft_deleted')).toEqual({
      suspend: false,
      reactivate: false,
      softDelete: false,
      restore: true,
      permanentDelete: true,
    });
  });

  it('permanent delete is never offered for a company that is not soft-deleted', () => {
    for (const status of ['active', 'suspended', 'unknown', '']) {
      expect(companyActionsFor(status).permanentDelete).toBe(false);
    }
  });
});

describe('purge helpers', () => {
  it('builds the exact confirmation phrase the backend expects', () => {
    expect(purgePhrase('acme-corp')).toBe('DELETE acme-corp');
  });

  it('is eligible only once the retention window has ended', () => {
    const now = new Date('2026-12-02T12:00:00Z');
    expect(isPurgeEligible('2026-12-02T11:59:59Z', now)).toBe(true);
    expect(isPurgeEligible('2026-12-02T12:00:00Z', now)).toBe(true);
    expect(isPurgeEligible('2026-12-02T12:00:01Z', now)).toBe(false);
    expect(isPurgeEligible(null, now)).toBe(false);
    expect(isPurgeEligible('not a date', now)).toBe(false);
  });
});

describe('isReasonValid', () => {
  it('requires at least 3 non-space characters when required', () => {
    expect(isReasonValid('', true)).toBe(false);
    expect(isReasonValid('  ab  ', true)).toBe(false);
    expect(isReasonValid('abc', true)).toBe(true);
    expect(isReasonValid('   abc   ', true)).toBe(true);
  });

  it('always accepts anything when optional', () => {
    expect(isReasonValid('', false)).toBe(true);
    expect(isReasonValid('x', false)).toBe(true);
  });
});

describe('toneFor', () => {
  it.each([
    ['active', 'success'],
    ['succeeded', 'success'],
    ['healthy', 'success'],
    ['suspended', 'warning'],
    ['degraded', 'warning'],
    ['rate_limited', 'warning'],
    ['unconfigured', 'warning'],
    ['soft_deleted', 'danger'],
    ['failed', 'danger'],
    ['unhealthy', 'danger'],
    ['disabled', 'danger'],
    ['something-new', 'neutral'],
    ['', 'neutral'],
    [null, 'neutral'],
    ['ACTIVE', 'success'],
  ] as const)('%s -> %s', (value, tone) => {
    expect(toneFor(value)).toBe(tone);
  });
});

describe('formatters', () => {
  it('formats bytes', () => {
    expect(formatBytes(0)).toBe('0 B');
    expect(formatBytes(512)).toBe('512 B');
    expect(formatBytes(1536)).toBe('1.5 KB');
    expect(formatBytes(5 * 1024 * 1024)).toBe('5.0 MB');
    expect(formatBytes(-5)).toBe('0 B');
    expect(formatBytes(null)).toBe('0 B');
  });

  it('formats money with extra precision for sub-dollar amounts', () => {
    expect(formatUsd(0)).toMatch(/0\.00/);
    expect(formatUsd(12.5)).toMatch(/12\.50/);
    expect(formatUsd(0.00125)).toMatch(/0\.0013|0\.0012/);
    expect(formatUsd(undefined)).toMatch(/0\.00/);
  });

  it('formats percentages and counts', () => {
    expect(formatPercent(0)).toBe('0%');
    expect(formatPercent(0.034)).toBe('3.4%');
    expect(formatPercent(0.5)).toBe('50%');
    expect(formatNumber(1234)).toMatch(/1.?234/);
    expect(formatNumber(NaN)).toBe('0');
  });

  it('humanizes status codes', () => {
    expect(humanize('soft_deleted')).toBe('Soft deleted');
    expect(humanize('revoke-sessions')).toBe('Revoke sessions');
    expect(humanize(null)).toBe('-');
  });
});

describe('query-string helpers', () => {
  it('parsePage falls back to 1 for anything that is not a positive integer', () => {
    expect(parsePage('3')).toBe(3);
    expect(parsePage(null)).toBe(1);
    expect(parsePage('0')).toBe(1);
    expect(parsePage('-4')).toBe(1);
    expect(parsePage('abc')).toBe(1);
  });

  it('localToIso converts datetime-local values and rejects garbage', () => {
    expect(localToIso('')).toBeUndefined();
    expect(localToIso('not-a-date')).toBeUndefined();
    expect(localToIso('2026-12-02T10:30')).toMatch(/^2026-12-02T\d{2}:30:00\.000Z$/);
  });
});

describe('purgeErrorMessage', () => {
  it('tells the admin to re-type the confirmation on a 422 (fixable) and does not echo server text', () => {
    const msg = purgeErrorMessage(new ApiError(422, 'Purge confirmation does not match'));
    expect(msg).toMatch(/re-type/i);
    expect(msg).not.toMatch(/cannot be deleted/i);
  });

  it('explains a 409 state conflict with the server reason and does not suggest retyping', () => {
    const msg = purgeErrorMessage(new ApiError(409, 'Retention window has not elapsed'));
    expect(msg).toContain('cannot be deleted right now');
    expect(msg).toContain('Retention window has not elapsed');
    expect(msg).not.toMatch(/re-type/i);
  });

  it('gives the 422 and 409 messages different wording', () => {
    expect(purgeErrorMessage(new ApiError(422, 'x'))).not.toBe(purgeErrorMessage(new ApiError(409, 'x')));
  });

  it('falls back to the standard message for other failures', () => {
    expect(purgeErrorMessage(new ApiError(500, 'boom'))).toBe('boom');
    expect(purgeErrorMessage(new TypeError('network'))).toMatch(/cannot reach the server/i);
  });
});
