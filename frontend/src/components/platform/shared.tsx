import type { UseQueryResult } from '@tanstack/react-query';
import { ChevronLeft, ChevronRight } from 'lucide-react';
import { useId, useState, type ComponentType, type ReactNode } from 'react';
import { getErrorMessage } from '../../lib/api';
import { formatDateTime, humanize, isPurgeEligible, isReasonValid, purgePhrase, toneFor } from '../../lib/saFormat';
import {
  Alert,
  Badge,
  Button,
  Card,
  Dialog,
  ErrorState,
  Input,
  Select,
  Skeleton,
} from '../ui';

export function StatusBadge({ value }: { value: string | null | undefined }) {
  return (
    <Badge variant={toneFor(value)} size="xs">
      {humanize(value)}
    </Badge>
  );
}

export function StatCard({
  label,
  value,
  hint,
  icon: Icon,
  tone = 'neutral',
}: {
  label: string;
  value: ReactNode;
  hint?: ReactNode;
  icon?: ComponentType<{ className?: string }>;
  tone?: 'neutral' | 'danger' | 'warning' | 'success';
}) {
  const toneClass = {
    neutral: 'text-[var(--text-muted)]',
    danger: 'text-[var(--danger)]',
    warning: 'text-[var(--warning)]',
    success: 'text-[var(--success)]',
  }[tone];
  return (
    <Card className="p-4">
      <div className="flex items-center justify-between gap-2">
        <p className="text-xs font-medium text-[var(--text-muted)]">{label}</p>
        {Icon && <Icon className={`h-4 w-4 ${toneClass}`} />}
      </div>
      <p className="mt-2 text-2xl font-semibold tabular-nums tracking-tight text-[var(--text)]">{value}</p>
      {hint && <p className="mt-1 text-xs text-[var(--text-subtle)]">{hint}</p>}
    </Card>
  );
}

export function SectionCard({
  title,
  description,
  actions,
  children,
}: {
  title: string;
  description?: string;
  actions?: ReactNode;
  children: ReactNode;
}) {
  return (
    <Card>
      <div className="flex flex-wrap items-start justify-between gap-3 px-5 pb-3 pt-5">
        <div>
          <h2 className="text-sm font-semibold text-[var(--text)]">{title}</h2>
          {description && <p className="mt-0.5 text-xs text-[var(--text-muted)]">{description}</p>}
        </div>
        {actions}
      </div>
      <div className="px-5 pb-5">{children}</div>
    </Card>
  );
}

export function Pagination({
  page,
  pageSize,
  total,
  onPage,
}: {
  page: number;
  pageSize: number;
  total: number;
  onPage: (page: number) => void;
}) {
  const pages = Math.max(1, Math.ceil(total / pageSize));
  const from = total === 0 ? 0 : (page - 1) * pageSize + 1;
  const to = Math.min(total, page * pageSize);
  return (
    <div className="flex flex-wrap items-center justify-between gap-3 pt-3 text-xs text-[var(--text-muted)]">
      <span>
        {from}-{to} of {total}
      </span>
      <div className="flex items-center gap-2">
        <Button variant="outline" size="sm" disabled={page <= 1} onClick={() => onPage(page - 1)} aria-label="Previous page">
          <ChevronLeft className="h-3.5 w-3.5" />
        </Button>
        <span aria-live="polite">
          Page {page} of {pages}
        </span>
        <Button
          variant="outline"
          size="sm"
          disabled={page >= pages}
          onClick={() => onPage(page + 1)}
          aria-label="Next page"
        >
          <ChevronRight className="h-3.5 w-3.5" />
        </Button>
      </div>
    </div>
  );
}

/** Loading skeleton, error-with-retry, or the data. Keeps every page's states consistent. */
export function QueryState<T>({
  query,
  children,
  rows = 4,
}: {
  query: UseQueryResult<T>;
  children: (data: T) => ReactNode;
  rows?: number;
}) {
  if (query.isPending) {
    return (
      <div role="status" aria-label="Loading" className="space-y-2">
        {Array.from({ length: rows }, (_, i) => (
          <Skeleton key={i} className="h-10 w-full" />
        ))}
      </div>
    );
  }
  if (query.isError) {
    return <ErrorState message={getErrorMessage(query.error)} onRetry={() => void query.refetch()} />;
  }
  return <>{children(query.data)}</>;
}

const TEXTAREA_CLASSES =
  'block w-full rounded-[var(--radius-md)] border border-[var(--border)] bg-[var(--surface)] px-3 py-2 text-sm text-[var(--text)] placeholder:text-[var(--text-subtle)] focus:border-[var(--primary)] focus:outline-none focus:ring-2 focus:ring-[var(--primary)]/20';

export function ReasonField({
  value,
  onChange,
  required,
  label = 'Reason',
}: {
  value: string;
  onChange: (value: string) => void;
  required: boolean;
  label?: string;
}) {
  const id = useId();
  return (
    <div className="space-y-1.5">
      <label htmlFor={id} className="block text-xs font-medium text-[var(--text-muted)]">
        {label}
        {required ? '' : ' (optional)'}
      </label>
      <textarea
        id={id}
        rows={3}
        maxLength={500}
        value={value}
        onChange={(event) => onChange(event.target.value)}
        className={TEXTAREA_CLASSES}
        placeholder="Recorded in the security log"
      />
    </div>
  );
}

/** Confirmation dialog that collects an audit reason before a state-changing action. */
export function ReasonDialog({
  open,
  onOpenChange,
  title,
  description,
  confirmLabel,
  variant = 'danger',
  reasonRequired,
  confirmPhrase,
  error,
  loading,
  onSubmit,
}: {
  open: boolean;
  onOpenChange: (open: boolean) => void;
  title: string;
  description: string;
  confirmLabel: string;
  /** When set, the operator must type this exact phrase. */
  confirmPhrase?: string;
  variant?: 'danger' | 'primary';
  reasonRequired: boolean;
  error?: string | null;
  loading?: boolean;
  onSubmit: (reason: string | undefined) => void;
}) {
  const [reason, setReason] = useState('');
  const [phrase, setPhrase] = useState('');
  const valid = isReasonValid(reason, reasonRequired) && (!confirmPhrase || phrase === confirmPhrase);
  return (
    <Dialog
      open={open}
      onOpenChange={(next) => {
        if (!next) {
          setReason('');
          setPhrase('');
        }
        onOpenChange(next);
      }}
      title={title}
      description={description}
      maxWidth="max-w-md"
    >
      <form
        className="space-y-4"
        onSubmit={(event) => {
          event.preventDefault();
          if (!valid || loading) return;
          const trimmed = reason.trim();
          onSubmit(trimmed ? trimmed : undefined);
        }}
      >
        {error && <Alert kind="error">{error}</Alert>}
        <ReasonField value={reason} onChange={setReason} required={reasonRequired} />
        {confirmPhrase && (
          <Input
            label={`Type: ${confirmPhrase}`}
            value={phrase}
            autoComplete="off"
            spellCheck={false}
            onChange={(event) => setPhrase(event.target.value)}
          />
        )}
        <div className="flex items-center justify-end gap-2">
          <Button type="button" variant="ghost" size="sm" disabled={loading} onClick={() => onOpenChange(false)}>
            Cancel
          </Button>
          <Button type="submit" variant={variant} size="sm" loading={loading} disabled={!valid}>
            {confirmLabel}
          </Button>
        </div>
      </form>
    </Dialog>
  );
}

/**
 * Permanent delete: the operator must type the company slug AND the exact phrase, plus a reason.
 * The button stays disabled until both match; the backend re-validates every gate regardless.
 */
export function PurgeDialog({
  open,
  onOpenChange,
  slug,
  purgeEligibleAt,
  error,
  loading,
  onSubmit,
}: {
  open: boolean;
  onOpenChange: (open: boolean) => void;
  slug: string;
  purgeEligibleAt: string | null;
  error?: string | null;
  loading?: boolean;
  onSubmit: (input: { confirm_slug: string; confirmation_phrase: string; reason: string }) => void;
}) {
  const [confirmSlug, setConfirmSlug] = useState('');
  const [phrase, setPhrase] = useState('');
  const [reason, setReason] = useState('');
  const eligible = isPurgeEligible(purgeEligibleAt);
  const expectedPhrase = purgePhrase(slug);
  const valid = confirmSlug === slug && phrase === expectedPhrase && isReasonValid(reason, true);

  function reset() {
    setConfirmSlug('');
    setPhrase('');
    setReason('');
  }

  return (
    <Dialog
      open={open}
      onOpenChange={(next) => {
        if (!next) reset();
        onOpenChange(next);
      }}
      title="Permanently delete company"
      description="This erases every row and stored file for this company and cannot be undone."
      maxWidth="max-w-md"
    >
      <form
        className="space-y-4"
        onSubmit={(event) => {
          event.preventDefault();
          if (!valid || loading) return;
          onSubmit({ confirm_slug: confirmSlug, confirmation_phrase: phrase, reason: reason.trim() });
        }}
      >
        {!eligible && (
          <Alert kind="warning">
            {purgeEligibleAt
              ? `The retention window ends ${formatDateTime(purgeEligibleAt)}. The server will refuse until then.`
              : 'The server refuses a purge until the company has been soft-deleted for the full retention window.'}
          </Alert>
        )}
        {error && <Alert kind="error">{error}</Alert>}
        <Input
          label={`Type the company slug: ${slug}`}
          value={confirmSlug}
          autoComplete="off"
          spellCheck={false}
          onChange={(event) => setConfirmSlug(event.target.value)}
        />
        <Input
          label={`Type: ${expectedPhrase}`}
          value={phrase}
          autoComplete="off"
          spellCheck={false}
          onChange={(event) => setPhrase(event.target.value)}
        />
        <ReasonField value={reason} onChange={setReason} required />
        <div className="flex items-center justify-end gap-2">
          <Button type="button" variant="ghost" size="sm" disabled={loading} onClick={() => onOpenChange(false)}>
            Cancel
          </Button>
          <Button type="submit" variant="danger" size="sm" loading={loading} disabled={!valid}>
            Delete permanently
          </Button>
        </div>
      </form>
    </Dialog>
  );
}

const PERIOD_OPTIONS = [7, 30, 90] as const;

export function PeriodSelect({ days, onChange }: { days: number; onChange: (days: number) => void }) {
  return (
    <div className="w-40">
      <Select label="Period" value={String(days)} onChange={(event) => onChange(Number(event.target.value))}>
        {PERIOD_OPTIONS.map((d) => (
          <option key={d} value={d}>
            Last {d} days
          </option>
        ))}
      </Select>
    </div>
  );
}
