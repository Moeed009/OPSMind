import { describe, expect, it } from 'vitest';
import { bucketRuns } from './runBuckets';
import type { WorkflowRun } from './runsApi';

const now = new Date(2026, 4, 20, 12);
const run = (daysAgo: number, status: string) =>
  ({ status, started_at: new Date(2026, 4, 20 - daysAgo, 9).toISOString() }) as WorkflowRun;

describe('bucketRuns', () => {
  it('counts outcomes per local day across 14 days', () => {
    const buckets = bucketRuns([run(0, 'succeeded'), run(0, 'failed'), run(1, 'waiting_human')], false, now);
    expect(buckets).toHaveLength(14);
    expect(buckets[13]).toMatchObject({ succeeded: 1, failed: 1, other: 0 });
    expect(buckets[12]).toMatchObject({ succeeded: 0, failed: 0, other: 1 });
  });

  it('starts at the oldest loaded run when the list was truncated', () => {
    expect(bucketRuns([run(0, 'succeeded'), run(3, 'failed')], true, now)).toHaveLength(4);
  });
});
