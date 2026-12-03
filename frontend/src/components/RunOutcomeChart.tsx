import { useMemo, useState } from 'react';
import { bucketRuns, type Outcome } from '../lib/runBuckets';
import type { WorkflowRun } from '../lib/runsApi';

const PLOT_HEIGHT = 168;

const SERIES: { key: Outcome; label: string; color: string }[] = [
  { key: 'succeeded', label: 'Succeeded', color: 'var(--viz-1)' },
  { key: 'failed', label: 'Failed', color: 'var(--viz-fail)' },
  { key: 'other', label: 'In progress or waiting', color: 'var(--viz-wait)' },
];

const shortDate = (date: Date) =>
  date.toLocaleDateString(undefined, { month: 'short', day: 'numeric' });

export function RunOutcomeChart({ runs, truncated }: { runs: WorkflowRun[]; truncated: boolean }) {
  const buckets = useMemo(() => bucketRuns(runs, truncated), [runs, truncated]);
  const [hovered, setHovered] = useState<number | null>(null);

  const peak = Math.max(1, ...buckets.map((b) => b.succeeded + b.failed + b.other));
  const step = Math.max(1, Math.ceil(peak / 4));
  const ceiling = step * Math.ceil(peak / step);
  const ticks = Array.from({ length: ceiling / step + 1 }, (_, i) => i * step);
  const labelEvery = buckets.length > 8 ? 3 : 1;
  const active = hovered !== null ? buckets[hovered] : null;

  return (
    <figure className="px-4 pb-4 pt-4 sm:px-5">
      <figcaption className="mb-4 flex flex-wrap gap-x-4 gap-y-1 text-xs text-[var(--text-muted)]">
        {SERIES.map((series) => (
          <span key={series.key} className="inline-flex items-center gap-1.5">
            <span className="h-2 w-2 rounded-[2px]" style={{ background: series.color }} />
            {series.label}
          </span>
        ))}
      </figcaption>

      <div className="relative pl-7" aria-hidden="true">
        <div className="relative" style={{ height: PLOT_HEIGHT }}>
          {ticks.map((tick) => (
            <div
              key={tick}
              className="absolute inset-x-0 border-t border-[var(--viz-grid)]"
              style={{ bottom: `${(tick / ceiling) * 100}%` }}
            >
              <span className="absolute -left-7 -top-2 w-5 text-right text-[11px] tabular-nums text-[var(--text-subtle)]">
                {tick}
              </span>
            </div>
          ))}

          <div className="absolute inset-0 flex">
            {buckets.map((bucket, index) => {
              const segments = SERIES.filter((series) => bucket[series.key] > 0);
              return (
                <div
                  key={bucket.key}
                  onMouseEnter={() => setHovered(index)}
                  onMouseLeave={() => setHovered(null)}
                  className={`relative flex flex-1 flex-col-reverse items-center rounded-[var(--radius-sm)] ${
                    hovered === index ? 'bg-[color-mix(in_srgb,var(--text)_5%,transparent)]' : ''
                  }`}
                >
                  {segments.map((series, i) => (
                    <div
                      key={series.key}
                      className="w-[60%] max-w-6 shrink-0"
                      style={{
                        height: `max(3px, calc(${(bucket[series.key] / ceiling) * 100}% - ${i > 0 ? 2 : 0}px))`,
                        marginBottom: i > 0 ? 2 : 0,
                        background: series.color,
                        borderRadius: i === segments.length - 1 ? '4px 4px 0 0' : 0,
                      }}
                    />
                  ))}
                </div>
              );
            })}
          </div>

          {active && hovered !== null && (
            <div
              className="pointer-events-none absolute top-0 z-10 w-44 rounded-[var(--radius-lg)] border border-[var(--border)] bg-[var(--surface-elevated)] p-3 text-xs shadow-[var(--shadow-md)]"
              style={
                hovered < buckets.length / 2
                  ? { left: `calc(${((hovered + 1) / buckets.length) * 100}% + 4px)` }
                  : { right: `calc(${((buckets.length - hovered) / buckets.length) * 100}% + 4px)` }
              }
            >
              <p className="mb-1.5 font-medium text-[var(--text)]">
                {active.date.toLocaleDateString(undefined, {
                  weekday: 'short',
                  month: 'short',
                  day: 'numeric',
                })}
              </p>
              {SERIES.map((series) => (
                <p key={series.key} className="flex items-center gap-1.5 text-[var(--text-muted)]">
                  <span className="h-2 w-2 rounded-[2px]" style={{ background: series.color }} />
                  <span className="flex-1">{series.label}</span>
                  <span className="tabular-nums text-[var(--text)]">{active[series.key]}</span>
                </p>
              ))}
            </div>
          )}
        </div>

        <div className="mt-2 flex">
          {buckets.map((bucket, index) => (
            <span
              key={bucket.key}
              className="flex-1 overflow-visible whitespace-nowrap text-center text-[11px] text-[var(--text-subtle)]"
            >
              {(buckets.length - 1 - index) % labelEvery === 0 ? shortDate(bucket.date) : ''}
            </span>
          ))}
        </div>
      </div>

      <table className="sr-only">
        <caption>Workflow runs per day</caption>
        <thead>
          <tr>
            <th scope="col">Day</th>
            {SERIES.map((series) => (
              <th key={series.key} scope="col">
                {series.label}
              </th>
            ))}
          </tr>
        </thead>
        <tbody>
          {buckets.map((bucket) => (
            <tr key={bucket.key}>
              <th scope="row">{shortDate(bucket.date)}</th>
              {SERIES.map((series) => (
                <td key={series.key}>{bucket[series.key]}</td>
              ))}
            </tr>
          ))}
        </tbody>
      </table>
    </figure>
  );
}
