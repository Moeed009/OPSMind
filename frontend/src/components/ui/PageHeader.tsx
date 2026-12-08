import type { ReactNode } from 'react';

export interface PageHeaderProps {
  title: string;
  description?: string;
  badge?: ReactNode;
  actions?: ReactNode;
}

export function PageHeader({ title, description, badge, actions }: PageHeaderProps) {
  return (
    <div className="flex flex-col gap-4 pb-6 sm:flex-row sm:items-start sm:justify-between">
      <div className="min-w-0">
        <span aria-hidden="true" className="mb-3 block h-[3px] w-8 rounded-full bg-[var(--signal)]" />
        <div className="flex items-center gap-2.5 flex-wrap">
          <h1 className="font-display text-[26px] font-bold leading-[1.1] tracking-[-0.025em] text-[var(--text)]">
            {title}
          </h1>
          {badge}
        </div>
        {description && (
          <p className="mt-1.5 text-sm text-[var(--text-muted)] leading-relaxed">{description}</p>
        )}
      </div>
      {actions && <div className="flex items-center gap-2 shrink-0 flex-wrap">{actions}</div>}
    </div>
  );
}
