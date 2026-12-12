import { describe, expect, it } from 'vitest';
import {
  formatBytes,
  formatVideoDuration,
  getSocialVideoPublishState,
} from './socialVideosApi';

describe('getSocialVideoPublishState', () => {
  const now = Date.parse('2026-12-12T12:00:00Z');

  it('returns queued when published_platforms is empty', () => {
    const res = getSocialVideoPublishState({ published_platforms: {} }, now);
    expect(res.overall).toBe('queued');
    expect(res.label).toBe('Queued (unpublished)');
    expect(res.platforms).toEqual([]);
  });

  it('returns publishing for an active unexpired claim', () => {
    const res = getSocialVideoPublishState(
      {
        published_platforms: {
          instagram: {
            status: 'publishing',
            claimed_at: '2026-12-12T11:59:00Z',
            claim_expires_at: '2026-12-12T12:05:00Z',
          },
        },
      },
      now,
    );
    expect(res.overall).toBe('publishing');
    expect(res.label).toBe('Publishing...');
    expect(res.platforms[0].kind).toBe('publishing');
    expect(res.platforms[0].label).toBe('Instagram: Publishing...');
  });

  it('returns claim_expired with operator guidance for a stale publishing claim', () => {
    const res = getSocialVideoPublishState(
      {
        published_platforms: {
          facebook: {
            status: 'publishing',
            claimed_at: '2026-12-12T11:40:00Z',
            claim_expires_at: '2026-12-12T11:50:00Z',
          },
        },
      },
      now,
    );
    expect(res.overall).toBe('claim_expired');
    expect(res.label).toBe('Publish unconfirmed (claim expired)');
    expect(res.platforms[0].kind).toBe('claim_expired');
    expect(res.platforms[0].detail).toContain('force republish');
  });

  it('returns published when all platform entries are published', () => {
    const res = getSocialVideoPublishState(
      {
        published_platforms: {
          facebook: { status: 'published', post_id: 'fb_1', published_at: '2026-12-12T11:00:00Z' },
          instagram: { status: 'published', post_id: 'ig_1', published_at: '2026-12-12T11:02:00Z' },
        },
      },
      now,
    );
    expect(res.overall).toBe('published');
    expect(res.platforms).toHaveLength(2);
    expect(res.platforms.every((p) => p.kind === 'published')).toBe(true);
  });

  it('prioritizes claim_expired over published in mixed platform states', () => {
    const res = getSocialVideoPublishState(
      {
        published_platforms: {
          facebook: { status: 'published', post_id: 'fb_1' },
          instagram: {
            status: 'publishing',
            claim_expires_at: '2026-12-12T11:55:00Z',
          },
        },
      },
      now,
    );
    expect(res.overall).toBe('claim_expired');
  });
});

describe('formatters', () => {
  it('formats bytes and video durations cleanly', () => {
    expect(formatBytes(512)).toBe('512 B');
    expect(formatBytes(2048)).toBe('2.0 KB');
    expect(formatBytes(5 * 1024 * 1024)).toBe('5.0 MB');
    expect(formatVideoDuration(12.5)).toBe('12.5s');
    expect(formatVideoDuration(75)).toBe('1m 15s');
  });
});
