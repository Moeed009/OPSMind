import { useEffect, useState } from 'react';
import { useSearchParams } from 'react-router-dom';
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
import { formatDateTime, humanize, localToIso, parsePage } from '../../lib/saFormat';
import { useSecurityLogs } from '../../lib/saHooks';

const OUTCOMES = ['succeeded', 'failed', 'partial', 'rate_limited'] as const;

export default function PlatformSecurityLogsPage() {
  const [params, setParams] = useSearchParams();
  const page = parsePage(params.get('page'));
  const action = params.get('action') ?? '';
  const outcome = params.get('outcome') ?? '';
  const targetId = params.get('target_id') ?? '';
  const since = params.get('since') ?? '';
  const until = params.get('until') ?? '';
  const [actionInput, setActionInput] = useState(action);
  const [targetIdInput, setTargetIdInput] = useState(targetId);

  function update(next: Record<string, string>) {
    const merged = new URLSearchParams(params);
    for (const [key, value] of Object.entries(next)) {
      if (value) merged.set(key, value);
      else merged.delete(key);
    }
    setParams(merged, { replace: true });
  }

  useEffect(() => {
    if (actionInput.trim() === action) return undefined;
    const timer = window.setTimeout(() => update({ action: actionInput.trim(), page: '' }), 300);
    return () => window.clearTimeout(timer);
    // eslint-disable-next-line react-hooks/exhaustive-deps -- update() only closes over params
  }, [actionInput]);

  useEffect(() => {
    if (targetIdInput.trim() === targetId) return undefined;
    const timer = window.setTimeout(() => update({ target_id: targetIdInput.trim(), page: '' }), 300);
    return () => window.clearTimeout(timer);
    // eslint-disable-next-line react-hooks/exhaustive-deps -- update() only closes over params
  }, [targetIdInput]);

  const logs = useSecurityLogs({
    page,
    action: action || undefined,
    outcome: outcome || undefined,
    target_id: targetId || undefined,
    since: localToIso(since),
    until: localToIso(until),
  });

  return (
    <div className="space-y-4">
      <PageHeader
        title="Security logs"
        description="Append-only record of every platform administration action and sign-in attempt."
      />

      <div className="grid gap-3 sm:grid-cols-2 lg:grid-cols-5">
        <Input
          label="Action"
          placeholder="e.g. superadmin.company_suspended"
          value={actionInput}
          onChange={(event) => setActionInput(event.target.value)}
        />
        <Select label="Outcome" value={outcome} onChange={(event) => update({ outcome: event.target.value, page: '' })}>
          <option value="">All outcomes</option>
          {OUTCOMES.map((o) => (
            <option key={o} value={o}>
              {humanize(o)}
            </option>
          ))}
        </Select>
        <Input
          label="Target ID"
          placeholder="Company or user UUID"
          value={targetIdInput}
          onChange={(event) => setTargetIdInput(event.target.value)}
        />
        <Input
          label="From"
          type="datetime-local"
          value={since}
          onChange={(event) => update({ since: event.target.value, page: '' })}
        />
        <Input
          label="To"
          type="datetime-local"
          value={until}
          onChange={(event) => update({ until: event.target.value, page: '' })}
        />
      </div>

      <QueryState query={logs} rows={6}>
        {(data) =>
          data.items.length === 0 ? (
            <EmptyState title="No log entries" description="Nothing matches these filters." />
          ) : (
            <div>
              <Table aria-label="Security logs">
                <TableHeader>
                  <TableRow>
                    <TableHead>When</TableHead>
                    <TableHead>Action</TableHead>
                    <TableHead>Outcome</TableHead>
                    <TableHead>Actor</TableHead>
                    <TableHead>Target</TableHead>
                    <TableHead>IP</TableHead>
                  </TableRow>
                </TableHeader>
                <TableBody>
                  {data.items.map((log) => (
                    <TableRow key={log.id}>
                      <TableCell className="whitespace-nowrap text-[var(--text-muted)]">
                        {formatDateTime(log.created_at)}
                      </TableCell>
                      <TableCell>
                        <div className="font-mono text-xs">{log.action}</div>
                        {Object.keys(log.details).length > 0 && (
                          <details className="mt-1">
                            <summary className="cursor-pointer text-xs text-[var(--text-subtle)] hover:text-[var(--text)]">
                              Details
                            </summary>
                            <pre className="mt-1 max-w-md overflow-x-auto whitespace-pre-wrap break-words rounded-[var(--radius-md)] bg-[var(--surface-muted)] p-2 text-[11px] text-[var(--text-muted)]">
                              {JSON.stringify(log.details, null, 2)}
                            </pre>
                          </details>
                        )}
                      </TableCell>
                      <TableCell>
                        <StatusBadge value={log.outcome} />
                      </TableCell>
                      <TableCell className="text-[var(--text-muted)]">{log.actor_email ?? '-'}</TableCell>
                      <TableCell className="text-[var(--text-muted)]">
                        {log.target_type ? `${log.target_type}${log.target_id ? `: ${log.target_id.slice(0, 8)}` : ''}` : '-'}
                      </TableCell>
                      <TableCell className="whitespace-nowrap font-mono text-xs text-[var(--text-muted)]">
                        {log.ip_address ?? '-'}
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
