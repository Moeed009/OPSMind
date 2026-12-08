import { Search, X } from 'lucide-react';
import { useEffect, useState } from 'react';
import { Link, useSearchParams } from 'react-router-dom';
import { Pagination, QueryState, StatusBadge } from '../../components/platform/shared';
import {
  Badge,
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
import { formatDate, humanize, parsePage } from '../../lib/saFormat';
import { useUsers } from '../../lib/saHooks';
import type { TenantRole } from '../../lib/saTypes';

const ROLES: readonly TenantRole[] = ['owner', 'admin', 'builder', 'reviewer', 'viewer'];
const UUID_PATTERN = /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/i;

export default function PlatformUsersPage() {
  const [params, setParams] = useSearchParams();
  const page = parsePage(params.get('page'));
  const q = params.get('q') ?? '';
  const role = params.get('role') ?? '';
  const active = params.get('active') ?? '';
  const rawCompany = params.get('company_id') ?? '';
  const companyId = UUID_PATTERN.test(rawCompany) ? rawCompany : '';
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

  const users = useUsers({
    page,
    q: q || undefined,
    role: role || undefined,
    company_id: companyId || undefined,
    is_active: active === 'true' ? true : active === 'false' ? false : undefined,
  });

  return (
    <div className="space-y-4">
      <PageHeader title="Users" description="Accounts across every company. Disable an account or end its sessions." />

      {companyId && (
        <div className="flex items-center gap-2 text-xs text-[var(--text-muted)]">
          <Badge variant="primary" size="sm">
            Filtered to one company
            <button
              type="button"
              aria-label="Clear company filter"
              onClick={() => update({ company_id: '', page: '' })}
              className="rounded-full p-0.5 hover:bg-[var(--surface-muted)]"
            >
              <X className="h-3 w-3" />
            </button>
          </Badge>
        </div>
      )}

      <div className="grid gap-3 sm:grid-cols-[1fr_11rem_11rem]">
        <div className="relative">
          <Search className="pointer-events-none absolute left-3 top-[2.05rem] h-4 w-4 text-[var(--text-subtle)]" />
          <Input
            label="Search"
            placeholder="Email or name"
            className="pl-9"
            value={search}
            onChange={(event) => setSearch(event.target.value)}
          />
        </div>
        <Select label="Role" value={role} onChange={(event) => update({ role: event.target.value, page: '' })}>
          <option value="">All roles</option>
          {ROLES.map((r) => (
            <option key={r} value={r}>
              {humanize(r)}
            </option>
          ))}
        </Select>
        <Select label="Account" value={active} onChange={(event) => update({ active: event.target.value, page: '' })}>
          <option value="">All accounts</option>
          <option value="true">Active</option>
          <option value="false">Disabled</option>
        </Select>
      </div>

      <QueryState query={users} rows={6}>
        {(data) =>
          data.items.length === 0 ? (
            <EmptyState title="No users found" description="Try a different search or clear the filters." />
          ) : (
            <div>
              <Table aria-label="Users">
                <TableHeader>
                  <TableRow>
                    <TableHead>User</TableHead>
                    <TableHead>Account</TableHead>
                    <TableHead>Companies</TableHead>
                    <TableHead>Sessions revoked</TableHead>
                    <TableHead>Created</TableHead>
                  </TableRow>
                </TableHeader>
                <TableBody>
                  {data.items.map((u) => (
                    <TableRow key={u.id}>
                      <TableCell>
                        <Link
                          to={`/platform/users/${u.id}`}
                          className="font-medium text-[var(--text)] hover:text-[var(--primary)] hover:underline"
                        >
                          {u.email}
                        </Link>
                        {u.full_name && <div className="text-xs text-[var(--text-subtle)]">{u.full_name}</div>}
                      </TableCell>
                      <TableCell>
                        <StatusBadge value={u.is_active ? 'active' : 'disabled'} />
                      </TableCell>
                      <TableCell className="text-[var(--text-muted)]">
                        {u.memberships.length === 0
                          ? '-'
                          : u.memberships
                              .slice(0, 2)
                              .map((m) => `${m.tenant_name} (${m.role})`)
                              .join(', ') + (u.memberships.length > 2 ? ` +${u.memberships.length - 2}` : '')}
                      </TableCell>
                      <TableCell className="whitespace-nowrap text-[var(--text-muted)]">
                        {formatDate(u.sessions_revoked_at)}
                      </TableCell>
                      <TableCell className="whitespace-nowrap text-[var(--text-muted)]">{formatDate(u.created_at)}</TableCell>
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
