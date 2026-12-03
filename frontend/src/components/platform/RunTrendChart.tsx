import type { RunTrendPoint } from '../../lib/saTypes';
import { formatNumber } from '../../lib/saFormat';

const WIDTH = 720;
const HEIGHT = 190;
const PAD = { top: 12, right: 8, bottom: 22, left: 36 };

/** Stacked daily bars: succeeded, failed, other. Pure SVG (no chart dependency), keyboard-inert, screen-reader summarised. */
export default function RunTrendChart({ trend }: { trend: RunTrendPoint[] }) {
  if (trend.length === 0) {
    return <p className="py-8 text-center text-sm text-[var(--text-muted)]">No runs in this period.</p>;
  }
  const totals = trend.map((p) => p.succeeded + p.failed + p.other);
  const max = Math.max(1, ...totals);
  const innerW = WIDTH - PAD.left - PAD.right;
  const innerH = HEIGHT - PAD.top - PAD.bottom;
  const slot = innerW / trend.length;
  const barW = Math.max(2, Math.min(28, slot * 0.7));
  const y = (value: number) => (value / max) * innerH;
  const sum = (key: 'succeeded' | 'failed' | 'other') => trend.reduce((acc, p) => acc + p[key], 0);
  const summary = `Daily runs over ${trend.length} days: ${sum('succeeded')} succeeded, ${sum('failed')} failed, ${sum('other')} other.`;
  const labelEvery = Math.max(1, Math.ceil(trend.length / 8));

  return (
    <div>
      <svg viewBox={`0 0 ${WIDTH} ${HEIGHT}`} role="img" aria-label={summary} className="h-auto w-full">
        <title>{summary}</title>
        <line
          x1={PAD.left}
          x2={WIDTH - PAD.right}
          y1={PAD.top + innerH}
          y2={PAD.top + innerH}
          style={{ stroke: 'var(--border)' }}
        />
        <text x={PAD.left - 6} y={PAD.top + 8} textAnchor="end" fontSize="10" style={{ fill: 'var(--text-subtle)' }}>
          {formatNumber(max)}
        </text>
        <text x={PAD.left - 6} y={PAD.top + innerH} textAnchor="end" fontSize="10" style={{ fill: 'var(--text-subtle)' }}>
          0
        </text>
        {trend.map((p, i) => {
          const x = PAD.left + i * slot + (slot - barW) / 2;
          const base = PAD.top + innerH;
          const hOk = y(p.succeeded);
          const hFail = y(p.failed);
          const hOther = y(p.other);
          return (
            <g key={p.day}>
              <title>{`${p.day}: ${p.succeeded} succeeded, ${p.failed} failed, ${p.other} other`}</title>
              <rect x={x} y={base - hOk} width={barW} height={hOk} style={{ fill: 'var(--success)' }} />
              <rect x={x} y={base - hOk - hFail} width={barW} height={hFail} style={{ fill: 'var(--danger)' }} />
              <rect
                x={x}
                y={base - hOk - hFail - hOther}
                width={barW}
                height={hOther}
                style={{ fill: 'var(--text-subtle)' }}
                opacity={0.45}
              />
              {i % labelEvery === 0 && (
                <text x={x + barW / 2} y={HEIGHT - 6} textAnchor="middle" fontSize="10" style={{ fill: 'var(--text-subtle)' }}>
                  {p.day.slice(5)}
                </text>
              )}
            </g>
          );
        })}
      </svg>
      <div className="mt-2 flex flex-wrap gap-4 text-xs text-[var(--text-muted)]">
        <span className="inline-flex items-center gap-1.5">
          <span className="h-2.5 w-2.5 rounded-sm" style={{ background: 'var(--success)' }} />
          Succeeded
        </span>
        <span className="inline-flex items-center gap-1.5">
          <span className="h-2.5 w-2.5 rounded-sm" style={{ background: 'var(--danger)' }} />
          Failed
        </span>
        <span className="inline-flex items-center gap-1.5">
          <span className="h-2.5 w-2.5 rounded-sm opacity-45" style={{ background: 'var(--text-subtle)' }} />
          Other
        </span>
      </div>
    </div>
  );
}
