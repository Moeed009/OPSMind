import type { WorkflowRun } from './runsApi';
import { runTone } from './runStatus';

const MAX_DAYS = 14;

export type Outcome = 'succeeded' | 'failed' | 'other';

export interface DayBucket {
  key: string;
  date: Date;
  succeeded: number;
  failed: number;
  other: number;
}

function dayKey(date: Date): string {
  return `${date.getFullYear()}-${date.getMonth()}-${date.getDate()}`;
}

function outcomeOf(status: string): Outcome {
  const tone = runTone(status);
  return tone === 'success' ? 'succeeded' : tone === 'danger' ? 'failed' : 'other';
}

/**
 * Buckets runs by local start day. When the list hit the page limit, days before the oldest
 * loaded run are unknown rather than empty, so the axis starts at that run's day.
 */
export function bucketRuns(
  runs: WorkflowRun[],
  truncated: boolean,
  now: Date = new Date(),
): DayBucket[] {
  const started = runs
    .map((run) => ({ run, at: run.started_at ?? run.finished_at }))
    .filter((entry): entry is { run: WorkflowRun; at: string } => Boolean(entry.at));
  if (started.length === 0) return [];

  const today = new Date(now.getFullYear(), now.getMonth(), now.getDate());
  const first = new Date(today);
  first.setDate(first.getDate() - (MAX_DAYS - 1));
  if (truncated) {
    const oldest = new Date(Math.min(...started.map((entry) => new Date(entry.at).getTime())));
    const oldestDay = new Date(oldest.getFullYear(), oldest.getMonth(), oldest.getDate());
    if (oldestDay > first) first.setTime(oldestDay.getTime());
  }

  const buckets: DayBucket[] = [];
  for (const day = new Date(first); day <= today; day.setDate(day.getDate() + 1)) {
    buckets.push({ key: dayKey(day), date: new Date(day), succeeded: 0, failed: 0, other: 0 });
  }
  const byKey = new Map(buckets.map((bucket) => [bucket.key, bucket]));
  for (const { run, at } of started) {
    const bucket = byKey.get(dayKey(new Date(at)));
    if (bucket) bucket[outcomeOf(run.status)] += 1;
  }
  return buckets;
}
