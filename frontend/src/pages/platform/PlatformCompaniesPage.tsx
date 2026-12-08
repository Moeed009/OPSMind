import { Search } from 'lucide-react';
import { useEffect, useState } from 'react';
import { Link, useSearchParams } from 'react-router-dom';
import { Pagination, QueryState, StatusBadge } from '../../components/platform/shared';
import {
  EmptyState,
  Input,
  PageHeader,
  Select,
  Table,
  TableBody,
  TableCell,
  TableHead,
  TableHeader,
  TableRow,
} from '../../components/ui';
import { useCompanies } from '../../lib/saHooks';
import { formatDate, formatNumber, humanize, parsePage } from '../../lib/saFormat';

const STATUSES = ['active', 'suspended', 'soft_deleted'] as const;
const PLANS = ['free', 'starter', 'pro'] as const;

export default function PlatformCompaniesPage() {
  const [params, setParams] = useSearchParams();
  const page = parsePage(params.get('page'));
  const q = params.get('q') ?? '';
  const status = params.get('status') ?? '';
  const plan = params.get('plan') ?? '';
  const [search, setSearch] = useState(q);

  function update(next: Record<string, string>) {
    const merged = new URLSearchParams(params);
    for (const [key, value] of Object.entries(next)) {
      if (value) merged.set(key, value);
      else merged.delete(key);
    }
    setParams(merged, { replace: true });
  }

  useEffect(() => {
    if (search.trim() === q) return undefined;
    const timer = window.setTimeout(() => update({ q: search.trim(), page: '' }), 300);
    return () => window.clearTimeout(timer);
    // eslint-disable-next-line react-hooks/exhaustive-deps -- update() only closes over params
  }, [search]);

  const companies = useCompanies({ page, q: q || undefined, status: status || undefined, plan: plan || undefined });

  return (
    <div className="space-y-4">
      <PageHeader title="Companies" description="Every company on the platform, with lifecycle controls." />

      <div className="grid gap-3 sm:grid-cols-[1fr_12rem_12rem]">
        <div className="relative">
          <Search className="pointer-events-none absolute left-3 top-[2.05rem] h-4 w-4 text-[var(--text-subtle)]" />
          <Input
            label="Search"
            placeholder="Name or slug"
            className="pl-9"
            value={search}
            onChange={(event) => setSearch(event.target.value)}
          />
        </div>
        <Select label="Status" value={status} onChange={(event) => update({ status: event.target.value, page: '' })}>
          <option value="">All statuses</option>
          {STATUSES.map((s) => (
            <option key={s} value={s}>
              {humanize(s)}
            </option>
          ))}
        </Select>
        <Select label="Plan" value={plan} onChange={(event) => update({ plan: event.target.value, page: '' })}>
          <option value="">All plans</option>
          {PLANS.map((p) => (
            <option key={p} value={p}>
              {humanize(p)}
            </option>
          ))}
        </Select>
      </div>

      <QueryState query={companies} rows={6}>
        {(data) =>
          data.items.length === 0 ? (
            <EmptyState title="No companies found" description="Try a different search or clear the filters." />
          ) : (
            <div>
              <Table aria-label="Companies">
                <TableHeader>
                  <TableRow>
                    <TableHead>Company</TableHead>
                    <TableHead>Owner</TableHead>
                    <TableHead>Status</TableHead>
                    <TableHead>Plan</TableHead>
                    <TableHead>Region</TableHead>
                    <TableHead className="text-right">Members</TableHead>
                    <TableHead className="text-right">Depts</TableHead>
                    <TableHead>Created</TableHead>
                  </TableRow>
                </TableHeader>
                <TableBody>
                  {data.items.map((c) => (
                    <TableRow key={c.id}>
                      <TableCell>
                        <Link
                          to={`/platform/companies/${c.id}`}
                          className="font-medium text-[var(--text)] hover:text-[var(--primary)] hover:underline"
                        >
                          {c.name}
                        </Link>
                        <div className="font-mono text-xs text-[var(--text-subtle)]">{c.slug}</div>
                      </TableCell>
                      <TableCell>
                        {c.owner_email ? (
                          <div>
                            <div className="text-sm text-[var(--text)]">{c.owner_name || 'Owner'}</div>
                            <div className="text-xs text-[var(--text-muted)]">{c.owner_email}</div>
                          </div>
                        ) : (
                          <span className="text-xs text-[var(--text-subtle)]">—</span>
                        )}
                      </TableCell>
                      <TableCell>
                        <StatusBadge value={c.status} />
                      </TableCell>
                      <TableCell>{humanize(c.plan)}</TableCell>
                      <TableCell className="uppercase">{c.region}</TableCell>
                      <TableCell className="text-right tabular-nums">{formatNumber(c.member_count)}</TableCell>
                      <TableCell className="text-right tabular-nums">{formatNumber(c.department_count)}</TableCell>
                      <TableCell className="whitespace-nowrap text-[var(--text-muted)]">
                        {formatDate(c.created_at)}
                      </TableCell>
                    </TableRow>
                  ))}
                </TableBody>
              </Table>
              <Pagination
                page={data.page}
                pageSize={data.page_size}
                total={data.total}
                onPage={(next) => update({ page: next > 1 ? String(next) : '' })}
              />
            </div>
          )
        }
      </QueryState>
    </div>
  );
}
