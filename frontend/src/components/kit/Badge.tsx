import type { ReactNode } from 'react';
import type { Role } from '../../lib/types';

export type BadgeVariant =
  | 'neutral'
  | 'primary'
  | 'success'
  | 'warning'
  | 'danger'
  | 'indigo'
  | 'emerald'
  | 'amber'
  | 'rose'
  | 'sky'
  | 'purple'
  | 'slate';

export type BadgeSize = 'xs' | 'sm' | 'md';

const VARIANT_STYLES: Record<BadgeVariant, string> = {
  neutral: 'bg-[var(--surface-muted)] text-[var(--text-muted)] border-[var(--border)]',
  slate: 'bg-[var(--surface-muted)] text-[var(--text-muted)] border-[var(--border)]',
  primary: 'bg-[var(--primary-soft)] text-[var(--primary)] border-[var(--primary)]/20',
  indigo: 'bg-[var(--primary-soft)] text-[var(--primary)] border-[var(--primary)]/20',
  success: 'bg-[var(--success-soft)] text-[var(--success)] border-[var(--success)]/20',
  emerald: 'bg-[var(--success-soft)] text-[var(--success)] border-[var(--success)]/20',
  warning: 'bg-[var(--warning-soft)] text-[var(--warning)] border-[var(--warning)]/20',
  amber: 'bg-[var(--warning-soft)] text-[var(--warning)] border-[var(--warning)]/20',
  danger: 'bg-[var(--danger-soft)] text-[var(--danger)] border-[var(--danger)]/20',
  rose: 'bg-[var(--danger-soft)] text-[var(--danger)] border-[var(--danger)]/20',
  sky: 'bg-sky-500/10 text-sky-700 dark:text-sky-400 border-sky-500/25',
  purple: 'bg-purple-500/10 text-purple-700 dark:text-purple-400 border-purple-500/25',
};

const SIZE_STYLES: Record<BadgeSize, string> = {
  xs: 'px-1.5 py-px text-[11px]',
  sm: 'px-2 py-0.5 text-xs',
  md: 'px-3 py-1 text-xs',
};

export function Badge({
  children,
  variant = 'neutral',
  size = 'sm',
  className = '',
}: {
  children: ReactNode;
  variant?: BadgeVariant;
  size?: BadgeSize;
  className?: string;
}) {
  return (
    <span
      className={`inline-flex items-center gap-1 rounded-[var(--radius-sm)] border font-medium whitespace-nowrap ${VARIANT_STYLES[variant]} ${SIZE_STYLES[size]} ${className}`}
    >
      {children}
    </span>
  );
}

export function RoleBadge({ role }: { role: Role }) {
  const map: Record<Role, BadgeVariant> = {
    owner: 'primary',
    admin: 'sky',
    builder: 'warning',
    reviewer: 'success',
    viewer: 'neutral',
  };

  return (
    <Badge variant={map[role] ?? 'neutral'} size="xs" className="capitalize">
      {role}
    </Badge>
  );
}
