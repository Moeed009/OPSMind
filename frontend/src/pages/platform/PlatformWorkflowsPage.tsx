import { useState } from 'react';
import { Link } from 'react-router-dom';
import RunTrendChart from '../../components/platform/RunTrendChart';
import { PeriodSelect, QueryState, SectionCard, StatCard, StatusBadge } from '../../components/platform/shared';
import {
  EmptyState,
  PageHeader,
  Table,
  TableBody,
  TableCell,
  TableHead,
  TableHeader,
  TableRow,
} from '../../components/ui';
import { formatDateTime, formatNumber, formatPercent, humanize } from '../../lib/saFormat';
import { useWorkflowsMonitoring } from '../../lib/saHooks';

export default function PlatformWorkflowsPage() {
  const [days, setDays] = useState<number>(30);
  const data = useWorkflowsMonitoring(days);

  return (
    <div className="space-y-6">
      <PageHeader
        title="Workflows"
        description="Run outcomes across all companies."
        actions={<PeriodSelect days={days} onChange={setDays} />}
      />
      <QueryState query={data} rows={6}>
        {(w) => (
          <div className="space-y-6">
            <section aria-label="Executions by status" className="grid grid-cols-2 gap-4 lg:grid-cols-4">
              {Object.entries(w.executions_by_status).length === 0 ? (
                <StatCard label="Executions" value="0" />
              ) : (
                Object.entries(w.executions_by_status)
                  .sort(([, a], [, b]) => b - a)
                  .map(([status, count]) => (
                    <StatCard
                      key={status}
                      label={humanize(status)}
                      value={formatNumber(count)}
                      tone={status === 'failed' ? 'danger' : status === 'succeeded' ? 'success' : 'neutral'}
                    />
                  ))
              )}
            </section>

            <SectionCard title="Daily runs" description={`Last ${w.days} days`}>
              <RunTrendChart trend={w.trend} />
            </SectionCard>

            <SectionCard title="Recent failures" description="Most recent failed runs. Error text is redacted by the server.">
              {w.recent_failed.length === 0 ? (
                <EmptyState title="No failures" description="No failed runs in this period." />
              ) : (
                <Table aria-label="Recent failed runs">
                  <TableHeader>
                    <TableRow>
                      <TableHead>Company</TableHead>
                      <TableHead>Status</TableHead>
                      <TableHead>Error</TableHead>
                      <TableHead>When</TableHead>
                    </TableRow>
                  </TableHeader>
                  <TableBody>
                    {w.recent_failed.map((r) => (
                      <TableRow key={r.run_id}>
                        <TableCell>
                          <Link
                            to={`/platform/companies/${r.tenant_id}`}
                            className="font-medium hover:text-[var(--primary)] hover:underline"
                          >
                            {r.tenant_name}
                          </Link>
                        </TableCell>
                        <TableCell>
                          <StatusBadge value={r.status} />
                        </TableCell>
                        <TableCell className="max-w-md truncate text-[var(--text-muted)]" title={r.error ?? undefined}>
                          {r.error ?? '-'}
                        </TableCell>
                        <TableCell className="whitespace-nowrap text-[var(--text-muted)]">
                          {formatDateTime(r.finished_at ?? r.created_at)}
                        </TableCell>
                      </TableRow>
                    ))}
                  </TableBody>
                </Table>
              )}
            </SectionCard>

            <SectionCard title="By company" description="Companies ranked by run volume.">
              {w.by_company.length === 0 ? (
                <EmptyState title="No runs" description="No runs in this period." />
              ) : (
                <Table aria-label="Runs by company">
                  <TableHeader>
                    <TableRow>
                      <TableHead>Company</TableHead>
                      <TableHead className="text-right">Total</TableHead>
                      <TableHead className="text-right">Succeeded</TableHead>
                      <TableHead className="text-right">Failed</TableHead>
                      <TableHead className="text-right">Failure rate</TableHead>
                    </TableRow>
                  </TableHeader>
                  <TableBody>
                    {w.by_company.map((c) => (
                      <TableRow key={c.tenant_id}>
                        <TableCell>
                          <Link
                            to={`/platform/companies/${c.tenant_id}`}
                            className="font-medium hover:text-[var(--primary)] hover:underline"
                          >
                            {c.tenant_name}
                          </Link>
                        </TableCell>
                        <TableCell className="text-right tabular-nums">{formatNumber(c.total)}</TableCell>
                        <TableCell className="text-right tabular-nums">{formatNumber(c.succeeded)}</TableCell>
                        <TableCell className="text-right tabular-nums">{formatNumber(c.failed)}</TableCell>
                        <TableCell className="text-right tabular-nums">
                          {formatPercent(c.total === 0 ? 0 : c.failed / c.total)}
                        </TableCell>
                      </TableRow>
                    ))}
                  </TableBody>
                </Table>
              )}
            </SectionCard>
          </div>
        )}
      </QueryState>
    </div>
  );
}
