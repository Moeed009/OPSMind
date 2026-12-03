import type { ComponentType, ReactNode } from 'react';
import { AlertCircle, AlertTriangle, CheckCircle2, Info, X } from 'lucide-react';
import { Spinner } from '../ui/Feedback';
import { BrandMark } from './Brand';

export { Spinner };

export function FullPageSpinner() {
  return (
    <div className="flex min-h-screen items-center justify-center bg-[var(--bg)]">
      <div className="flex flex-col items-center gap-4">
        <BrandMark className="h-10 w-10" />
        <div className="flex items-center gap-2 text-sm text-[var(--text-muted)]">
          <Spinner className="h-4 w-4" />
          Loading workspace
        </div>
      </div>
    </div>
  );
}

const ALERT_KINDS = {
  error: {
    icon: AlertCircle,
    cls: 'border-[var(--danger)]/25 bg-[var(--danger-soft)] [&>svg]:text-[var(--danger)]',
  },
  success: {
    icon: CheckCircle2,
    cls: 'border-[var(--success)]/25 bg-[var(--success-soft)] [&>svg]:text-[var(--success)]',
  },
  info: {
    icon: Info,
    cls: 'border-[var(--primary)]/25 bg-[var(--primary-soft)] [&>svg]:text-[var(--primary)]',
  },
  warning: {
    icon: AlertTriangle,
    cls: 'border-[var(--warning)]/25 bg-[var(--warning-soft)] [&>svg]:text-[var(--warning)]',
  },
} as const;

export function Alert({
  kind = 'error',
  onClose,
  children,
}: {
  kind?: keyof typeof ALERT_KINDS;
  onClose?: () => void;
  children: ReactNode;
}) {
  const { icon: Icon, cls } = ALERT_KINDS[kind];
  return (
    <div
      role={kind === 'error' ? 'alert' : 'status'}
      className={`flex items-start gap-2.5 rounded-[var(--radius-lg)] border px-3.5 py-3 text-[13px] leading-relaxed text-[var(--text)] ${cls}`}
    >
      <Icon className="mt-[3px] h-4 w-4 shrink-0" />
      <div className="min-w-0 flex-1">{children}</div>
      {onClose && (
        <button
          type="button"
          onClick={onClose}
          className="cursor-pointer rounded p-0.5 text-[var(--text-subtle)] transition-colors hover:text-[var(--text)]"
          aria-label="Dismiss alert"
        >
          <X className="h-3.5 w-3.5" />
        </button>
      )}
    </div>
  );
}

/** A single headline metric. Sits inside <StatGrid>, which draws the shared frame. */
export function StatCard({
  title,
  value,
  subtitle,
  icon: Icon,
  trend,
}: {
  title: string;
  value: string | number;
  subtitle?: string;
  icon: ComponentType<{ className?: string }>;
  trend?: ReactNode;
}) {
  return (
    <div className="min-w-0 bg-[var(--surface)] p-4 sm:p-5">
      <div className="flex items-center gap-2 text-[13px] text-[var(--text-muted)]">
        <Icon className="h-4 w-4 shrink-0 text-[var(--text-subtle)]" />
        <span className="truncate">{title}</span>
      </div>
      <div className="mt-3 flex flex-wrap items-center gap-2">
        <span className="font-display text-2xl font-semibold tabular-nums text-[var(--text)]">
          {value}
        </span>
        {trend}
      </div>
      {subtitle && <p className="mt-1 text-xs text-[var(--text-subtle)]">{subtitle}</p>}
    </div>
  );
}

/** One bordered strip of metrics, separated by hairlines. */
export function StatGrid({ children }: { children: ReactNode }) {
  return (
    <div className="grid grid-cols-2 gap-px overflow-hidden rounded-[var(--radius-xl)] border border-[var(--border)] bg-[var(--border)] xl:grid-cols-4">
      {children}
    </div>
  );
}
