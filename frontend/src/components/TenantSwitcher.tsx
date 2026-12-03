import { useQueryClient } from '@tanstack/react-query';
import { Building2, Check, ChevronsUpDown } from 'lucide-react';
import { useEffect, useRef, useState } from 'react';
import { useActiveTenant } from '../lib/hooks';
import { setTenantId } from '../lib/tenant';
import { Badge } from './kit';

function WorkspaceGlyph({ name }: { name: string }) {
  return (
    <span
      aria-hidden="true"
      className="flex h-5 w-5 shrink-0 items-center justify-center rounded-[var(--radius-sm)] bg-[var(--text)] text-[11px] font-semibold text-[var(--bg)]"
    >
      {name.charAt(0).toUpperCase()}
    </span>
  );
}

export default function TenantSwitcher() {
  const { tenants, active } = useActiveTenant();
  const queryClient = useQueryClient();
  const [open, setOpen] = useState(false);
  const dropdownRef = useRef<HTMLDivElement>(null);

  useEffect(() => {
    function handleClickOutside(event: MouseEvent) {
      if (dropdownRef.current && !dropdownRef.current.contains(event.target as Node)) {
        setOpen(false);
      }
    }
    document.addEventListener('mousedown', handleClickOutside);
    return () => document.removeEventListener('mousedown', handleClickOutside);
  }, []);

  if (!active) {
    return (
      <div className="flex h-8 items-center gap-2 px-2 text-[13px] text-[var(--text-muted)]">
        <Building2 className="h-3.5 w-3.5 text-[var(--text-subtle)]" />
        <span>No workspace</span>
      </div>
    );
  }

  const planVariant =
    active.plan.toLowerCase() === 'pro'
      ? 'primary'
      : active.plan.toLowerCase() === 'starter'
        ? 'sky'
        : 'neutral';

  if (tenants.length <= 1) {
    return (
      <div className="flex h-8 min-w-0 items-center gap-2 px-1.5 text-[13px] text-[var(--text)]">
        <WorkspaceGlyph name={active.name} />
        <span className="max-w-[140px] truncate font-medium sm:max-w-[180px]">
          {active.name}
        </span>
        <Badge variant={planVariant} size="xs" className="capitalize max-sm:hidden">
          {active.plan}
        </Badge>
      </div>
    );
  }

  return (
    <div className="relative inline-flex min-w-0 items-center" ref={dropdownRef}>
      <button
        type="button"
        onClick={() => setOpen((prev) => !prev)}
        aria-expanded={open}
        aria-haspopup="listbox"
        className="flex h-8 min-w-0 cursor-pointer items-center gap-2 rounded-[var(--radius-md)] px-1.5 text-[13px] text-[var(--text)] transition-colors hover:bg-[var(--surface-muted)]"
      >
        <WorkspaceGlyph name={active.name} />
        <span className="max-w-[130px] truncate font-medium sm:max-w-[170px]">
          {active.name}
        </span>
        <Badge variant={planVariant} size="xs" className="capitalize max-sm:hidden">
          {active.plan}
        </Badge>
        <ChevronsUpDown className="h-3.5 w-3.5 text-[var(--text-subtle)]" />
      </button>

      {open && (
        <div
          role="listbox"
          className="absolute left-0 top-full z-50 ws-pop mt-1.5 w-64 rounded-[var(--radius-xl)] border border-[var(--border)] bg-[var(--surface-elevated)] p-1.5 shadow-[var(--shadow-md)]"
        >
          <div className="px-2.5 py-1.5 text-xs font-medium text-[var(--text-subtle)]">
            Switch company
          </div>
          <div className="space-y-0.5">
            {tenants.map((t) => {
              const isSelected = t.id === active.id;
              return (
                <button
                  key={t.id}
                  type="button"
                  role="option"
                  aria-selected={isSelected}
                  onClick={() => {
                    if (t.id !== active.id) {
                      const isTenantQuery = (q: { queryKey: readonly unknown[] }) =>
                        q.queryKey[0] !== 'me';
                      setTenantId(t.id);
                      void queryClient.cancelQueries({ predicate: isTenantQuery });
                      queryClient.removeQueries({ type: 'inactive', predicate: isTenantQuery });
                      void queryClient.resetQueries({ predicate: isTenantQuery });
                    }
                    setOpen(false);
                  }}
                  className={`flex h-8 w-full cursor-pointer items-center justify-between rounded-[var(--radius-md)] px-2.5 text-[13px] transition-colors ${
                    isSelected
                      ? 'bg-[var(--surface-muted)] font-medium text-[var(--text)]'
                      : 'text-[var(--text-muted)] hover:bg-[var(--surface-muted)] hover:text-[var(--text)]'
                  }`}
                >
                  <div className="flex items-center gap-2 truncate">
                    <Building2 className="h-3.5 w-3.5 shrink-0" />
                    <span className="truncate">{t.name}</span>
                  </div>
                  {isSelected && <Check className="h-3.5 w-3.5 shrink-0" />}
                </button>
              );
            })}
          </div>
        </div>
      )}
    </div>
  );
}
