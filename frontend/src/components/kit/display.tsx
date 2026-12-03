import type { ComponentType, ReactNode } from 'react';
import { ArrowRight } from 'lucide-react';
import { Link } from 'react-router-dom';

const DOT_TONES = {
  success: 'bg-[var(--success)]',
  warning: 'bg-[var(--warning)]',
  danger: 'bg-[var(--danger)]',
  primary: 'bg-[var(--primary)]',
  neutral: 'bg-[var(--text-subtle)]',
} as const;

export type StatusTone = keyof typeof DOT_TONES;

export function StatusDot({ tone, pulse = false }: { tone: StatusTone; pulse?: boolean }) {
  return (
    <span
      aria-hidden="true"
      className={`inline-block h-1.5 w-1.5 shrink-0 rounded-full ${DOT_TONES[tone]} ${pulse ? 'animate-pulse' : ''}`}
    />
  );
}

/** Title row for a panel: heading, optional count, and one action slot. */
export function PanelHeader({
  title,
  description,
  count,
  action,
}: {
  title: ReactNode;
  description?: ReactNode;
  count?: ReactNode;
  action?: ReactNode;
}) {
  return (
    <div className="flex flex-wrap items-center justify-between gap-x-4 gap-y-2 border-b border-[var(--border)] px-4 py-3 sm:px-5">
      <div className="min-w-0">
        <h2 className="flex items-center gap-2 text-sm font-semibold text-[var(--text)]">
          {title}
          {count !== undefined && (
            <span className="text-[13px] font-normal tabular-nums text-[var(--text-subtle)]">
              {count}
            </span>
          )}
        </h2>
        {description && (
          <p className="mt-0.5 text-[13px] text-[var(--text-muted)]">{description}</p>
        )}
      </div>
      {action}
    </div>
  );
}

export function PanelLink({ to, children }: { to: string; children: ReactNode }) {
  return (
    <Link
      to={to}
      className="inline-flex items-center gap-1 rounded text-[13px] font-medium text-[var(--text-muted)] transition-colors hover:text-[var(--text)]"
    >
      {children}
      <ArrowRight className="h-3.5 w-3.5" />
    </Link>
  );
}

/** Quiet empty message for use inside a panel (EmptyState is for whole pages). */
export function PanelEmpty({
  icon: Icon,
  title,
  children,
  action,
}: {
  icon: ComponentType<{ className?: string }>;
  title: string;
  children?: ReactNode;
  action?: ReactNode;
}) {
  return (
    <div className="flex flex-col items-center px-6 py-10 text-center">
      <Icon className="h-5 w-5 text-[var(--text-subtle)]" />
      <p className="mt-2.5 text-sm font-medium text-[var(--text)]">{title}</p>
      {children && <p className="mt-1 max-w-xs text-[13px] text-[var(--text-muted)]">{children}</p>}
      {action && <div className="mt-4">{action}</div>}
    </div>
  );
}

export function Avatar({
  name,
  className = 'h-8 w-8 text-xs',
}: {
  name: string;
  className?: string;
}) {
  const initials =
    name
      .replace(/@.*/, '')
      .split(/[\s._-]+/)
      .filter(Boolean)
      .map((part) => part[0])
      .join('')
      .toUpperCase()
      .slice(0, 2) || 'U';
  return (
    <span
      aria-hidden="true"
      className={`inline-flex shrink-0 items-center justify-center rounded-full border border-[var(--border)] bg-[var(--surface-muted)] font-medium text-[var(--text-muted)] ${className}`}
    >
      {initials}
    </span>
  );
}

/** Mutually exclusive choices shown side by side. */
export function Segmented<T extends string>({
  value,
  onChange,
  options,
  label,
  className = '',
}: {
  value: T;
  onChange: (value: T) => void;
  options: { value: T; label: ReactNode }[];
  label: string;
  className?: string;
}) {
  return (
    <div
      role="group"
      aria-label={label}
      className={`inline-flex rounded-[var(--radius-lg)] bg-[var(--surface-muted)] p-0.5 ${className}`}
    >
      {options.map((option) => (
        <button
          key={option.value}
          type="button"
          aria-pressed={value === option.value}
          onClick={() => onChange(option.value)}
          className={`inline-flex min-h-8 flex-1 cursor-pointer items-center justify-center gap-1.5 rounded-[var(--radius-md)] px-3 text-[13px] font-medium transition-colors ${
            value === option.value
              ? 'bg-[var(--surface)] text-[var(--text)] shadow-[var(--shadow-sm)] ring-1 ring-[var(--border)]'
              : 'text-[var(--text-muted)] hover:text-[var(--text)]'
          }`}
        >
          {option.label}
        </button>
      ))}
    </div>
  );
}

/** Used-versus-limit bar. A null limit means there is no cap, so the bar stays empty. */
export function Meter({
  label,
  used,
  limit,
  format = String,
  unlimitedLabel = 'Unlimited',
}: {
  label: string;
  used: number;
  limit: number | null;
  format?: (value: number) => string;
  unlimitedLabel?: string;
}) {
  const pct = limit ? Math.min(100, Math.round((used / limit) * 100)) : 0;
  const fill =
    pct >= 100 ? 'bg-[var(--danger)]' : pct >= 85 ? 'bg-[var(--warning)]' : 'bg-[var(--viz-1)]';
  return (
    <div>
      <div className="flex items-baseline justify-between gap-3 text-[13px]">
        <span className="text-[var(--text-muted)]">{label}</span>
        <span className="tabular-nums text-[var(--text)]">
          <span className="font-medium">{format(used)}</span>
          <span className="text-[var(--text-subtle)]">
            {' / '}
            {limit === null ? unlimitedLabel : format(limit)}
          </span>
        </span>
      </div>
      <div
        className="mt-2 h-1.5 overflow-hidden rounded-full bg-[var(--surface-muted)]"
        role="progressbar"
        aria-label={label}
        aria-valuenow={limit === null ? undefined : pct}
        aria-valuemin={0}
        aria-valuemax={100}
      >
        {limit !== null && (
          <div className={`h-full rounded-full ${fill}`} style={{ width: `${pct}%` }} />
        )}
      </div>
    </div>
  );
}
