import * as RadixDialog from '@radix-ui/react-dialog';
import { CornerDownLeft, Search, Workflow, type LucideIcon } from 'lucide-react';
import { useEffect, useMemo, useState, type ComponentType, type KeyboardEvent } from 'react';
import { useNavigate } from 'react-router-dom';
import { departmentIcon } from '../../lib/departmentIcons';
import { useDepartments } from '../../lib/departmentsApi';
import { useAllDeptWorkflows } from '../../lib/deptWorkflowsApi';

interface CommandItem {
  key: string;
  group: string;
  label: string;
  detail?: string;
  to: string;
  icon: LucideIcon | ComponentType<{ className?: string }>;
}

export interface CommandPage {
  label: string;
  to: string;
  icon: ComponentType<{ className?: string }>;
}

function CommandList({ pages, onClose }: { pages: CommandPage[]; onClose: () => void }) {
  const navigate = useNavigate();
  const [query, setQuery] = useState('');
  const [cursor, setCursor] = useState(0);
  const { data: departments } = useDepartments();
  const { data: workflows } = useAllDeptWorkflows();

  const results = useMemo(() => {
    const deptNames = new Map((departments ?? []).map((d) => [d.id, d.name]));
    const all: CommandItem[] = [
      ...pages.map((p) => ({ key: p.to, group: 'Go to', label: p.label, to: p.to, icon: p.icon })),
      ...(departments ?? []).map((d) => ({
        key: d.id,
        group: 'Departments',
        label: d.name,
        detail: d.code,
        to: `/departments/${d.id}`,
        icon: departmentIcon(d.department_type),
      })),
      ...(workflows ?? []).map((w) => ({
        key: w.id,
        group: 'Workflows',
        label: w.name,
        detail: deptNames.get(w.department_id),
        to: `/departments/${w.department_id}/workflows/${w.id}`,
        icon: Workflow,
      })),
    ];
    const needle = query.trim().toLowerCase();
    if (!needle) return all.slice(0, 40);
    return all
      .filter((item) => `${item.label} ${item.detail ?? ''}`.toLowerCase().includes(needle))
      .slice(0, 40);
  }, [pages, departments, workflows, query]);

  const active = Math.min(cursor, Math.max(0, results.length - 1));

  useEffect(() => {
    document.getElementById(`command-option-${active}`)?.scrollIntoView?.({ block: 'nearest' });
  }, [active]);

  const go = (item: CommandItem) => {
    onClose();
    navigate(item.to);
  };

  const onKeyDown = (e: KeyboardEvent<HTMLInputElement>) => {
    if (results.length === 0) return;
    if (e.key === 'ArrowDown') {
      e.preventDefault();
      setCursor((active + 1) % results.length);
    } else if (e.key === 'ArrowUp') {
      e.preventDefault();
      setCursor((active - 1 + results.length) % results.length);
    } else if (e.key === 'Enter') {
      e.preventDefault();
      go(results[active]);
    }
  };

  return (
    <>
      <div className="flex items-center gap-3 border-b border-[var(--border)] px-4">
        <Search className="h-4 w-4 shrink-0 text-[var(--text-subtle)]" />
        <input
          autoFocus
          role="combobox"
          aria-expanded="true"
          aria-controls="command-results"
          aria-activedescendant={results.length > 0 ? `command-option-${active}` : undefined}
          aria-label="Search workspace"
          placeholder="Search pages, departments and workflows"
          value={query}
          onChange={(e) => {
            setQuery(e.target.value);
            setCursor(0);
          }}
          onKeyDown={onKeyDown}
          className="h-12 min-w-0 flex-1 bg-transparent text-sm text-[var(--text)] outline-none placeholder:text-[var(--text-subtle)]"
        />
      </div>
      <div id="command-results" role="listbox" aria-label="Results" className="max-h-80 overflow-y-auto p-2">
        {results.length === 0 ? (
          <p className="px-3 py-8 text-center text-[13px] text-[var(--text-muted)]">
            Nothing matches “{query}”.
          </p>
        ) : (
          results.map((item, index) => {
            const Icon = item.icon;
            return (
              <div key={`${item.group}-${item.key}`} role="presentation">
                {(index === 0 || results[index - 1].group !== item.group) && (
                  <div className="px-2.5 pb-1 pt-2 text-xs font-medium text-[var(--text-subtle)]">
                    {item.group}
                  </div>
                )}
                <div
                  id={`command-option-${index}`}
                  role="option"
                  aria-selected={index === active}
                  onMouseMove={() => setCursor(index)}
                  onClick={() => go(item)}
                  className={`flex h-9 cursor-pointer items-center gap-2.5 rounded-[var(--radius-md)] px-2.5 text-sm ${
                    index === active ? 'bg-[var(--surface-muted)] text-[var(--text)]' : 'text-[var(--text-muted)]'
                  }`}
                >
                  <Icon className="h-4 w-4 shrink-0 text-[var(--text-subtle)]" />
                  <span className="truncate">{item.label}</span>
                  {item.detail && (
                    <span className="truncate text-xs text-[var(--text-subtle)]">{item.detail}</span>
                  )}
                  {index === active && (
                    <CornerDownLeft className="ml-auto h-3.5 w-3.5 shrink-0 text-[var(--text-subtle)]" />
                  )}
                </div>
              </div>
            );
          })
        )}
      </div>
    </>
  );
}

export default function CommandMenu({ pages }: { pages: CommandPage[] }) {
  const [open, setOpen] = useState(false);

  useEffect(() => {
    const onKeyDown = (e: globalThis.KeyboardEvent) => {
      if ((e.metaKey || e.ctrlKey) && e.key.toLowerCase() === 'k') {
        e.preventDefault();
        setOpen((prev) => !prev);
      }
    };
    window.addEventListener('keydown', onKeyDown);
    return () => window.removeEventListener('keydown', onKeyDown);
  }, []);

  return (
    <RadixDialog.Root open={open} onOpenChange={setOpen}>
      <RadixDialog.Trigger asChild>
        <button
          type="button"
          aria-label="Search"
          className="inline-flex h-8 w-8 shrink-0 cursor-pointer items-center justify-center gap-2 rounded-[var(--radius-md)] text-[13px] text-[var(--text-subtle)] transition-colors hover:bg-[var(--surface-muted)] hover:text-[var(--text)] lg:w-52 lg:justify-start lg:border lg:border-[var(--border)] lg:bg-[var(--surface)] lg:px-2.5"
        >
          <Search className="h-4 w-4 shrink-0" />
          <span className="hidden flex-1 text-left lg:inline">Search</span>
          <kbd className="hidden rounded border border-[var(--border)] px-1 text-[11px] lg:inline">Ctrl K</kbd>
        </button>
      </RadixDialog.Trigger>
      <RadixDialog.Portal>
        <RadixDialog.Overlay className="ws-fade fixed inset-0 z-50 bg-black/45" />
        <RadixDialog.Content
          aria-describedby={undefined}
          className="ws-pop fixed left-1/2 top-[14vh] z-50 w-[calc(100%-2rem)] max-w-xl -translate-x-1/2 overflow-hidden rounded-[var(--radius-2xl)] border border-[var(--border)] bg-[var(--surface-elevated)] shadow-[var(--shadow-lg)] focus:outline-none"
        >
          <RadixDialog.Title className="sr-only">Search workspace</RadixDialog.Title>
          <CommandList pages={pages} onClose={() => setOpen(false)} />
        </RadixDialog.Content>
      </RadixDialog.Portal>
    </RadixDialog.Root>
  );
}
