import { Coins, Cpu } from 'lucide-react';
import { useState } from 'react';
import { PeriodSelect, QueryState, SectionCard, StatCard } from '../../components/platform/shared';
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
import { formatNumber, formatPercent, formatUsd } from '../../lib/saFormat';
import { useAiUsage } from '../../lib/saHooks';
import type { AiUsageRow } from '../../lib/saTypes';

function UsageTable({ title, label, rows }: { title: string; label: string; rows: AiUsageRow[] }) {
  return (
    <SectionCard title={title}>
      {rows.length === 0 ? (
        <EmptyState title="No usage" description="No AI calls in this period." />
      ) : (
        <Table aria-label={title}>
          <TableHeader>
            <TableRow>
              <TableHead>{label}</TableHead>
              <TableHead className="text-right">Calls</TableHead>
              <TableHead className="text-right">Tokens</TableHead>
              <TableHead className="text-right">Cost</TableHead>
            </TableRow>
          </TableHeader>
          <TableBody>
            {rows.map((r) => (
              <TableRow key={r.key}>
                <TableCell className="font-medium">{r.label}</TableCell>
                <TableCell className="text-right tabular-nums">{formatNumber(r.calls)}</TableCell>
                <TableCell className="text-right tabular-nums">{formatNumber(r.tokens)}</TableCell>
                <TableCell className="text-right tabular-nums">{formatUsd(r.cost_usd)}</TableCell>
              </TableRow>
            ))}
          </TableBody>
        </Table>
      )}
    </SectionCard>
  );
}

export default function PlatformAiUsagePage() {
  const [days, setDays] = useState<number>(30);
  const usage = useAiUsage(days);

  return (
    <div className="space-y-6">
      <PageHeader
        title="AI usage"
        description="Tokens, cost and error rates across all companies."
        actions={<PeriodSelect days={days} onChange={setDays} />}
      />
      <QueryState query={usage} rows={6}>
        {(u) => (
          <div className="space-y-6">
            <section aria-label="Totals" className="grid grid-cols-2 gap-4">
              <StatCard label="Tokens" value={formatNumber(u.total_tokens)} icon={Cpu} />
              <StatCard label="Cost" value={formatUsd(u.total_cost_usd)} icon={Coins} />
            </section>

            <UsageTable title="By company" label="Company" rows={u.by_company} />
            <UsageTable title="By provider" label="Provider" rows={u.by_provider} />

            <SectionCard title="By model">
              {u.by_model.length === 0 ? (
                <EmptyState title="No usage" description="No AI calls in this period." />
              ) : (
                <Table aria-label="Usage by model">
                  <TableHeader>
                    <TableRow>
                      <TableHead>Provider</TableHead>
                      <TableHead>Model</TableHead>
                      <TableHead className="text-right">Calls</TableHead>
                      <TableHead className="text-right">Tokens</TableHead>
                      <TableHead className="text-right">Cost</TableHead>
                    </TableRow>
                  </TableHeader>
                  <TableBody>
                    {u.by_model.map((m) => (
                      <TableRow key={`${m.provider}/${m.model}`}>
                        <TableCell>{m.provider}</TableCell>
                        <TableCell className="font-mono text-xs">{m.model}</TableCell>
                        <TableCell className="text-right tabular-nums">{formatNumber(m.calls)}</TableCell>
                        <TableCell className="text-right tabular-nums">{formatNumber(m.tokens)}</TableCell>
                        <TableCell className="text-right tabular-nums">{formatUsd(m.cost_usd)}</TableCell>
                      </TableRow>
                    ))}
                  </TableBody>
                </Table>
              )}
            </SectionCard>

            <div className="grid gap-6 lg:grid-cols-2">
              <SectionCard title="Error rate by provider">
                {u.error_rates.length === 0 ? (
                  <EmptyState title="No runs" description="No AI runs in this period." />
                ) : (
                  <Table aria-label="Error rate by provider">
                    <TableHeader>
                      <TableRow>
                        <TableHead>Provider</TableHead>
                        <TableHead className="text-right">Runs</TableHead>
                        <TableHead className="text-right">Failed</TableHead>
                        <TableHead className="text-right">Error rate</TableHead>
                      </TableRow>
                    </TableHeader>
                    <TableBody>
                      {u.error_rates.map((e) => (
                        <TableRow key={e.provider}>
                          <TableCell>{e.provider}</TableCell>
                          <TableCell className="text-right tabular-nums">{formatNumber(e.total_runs)}</TableCell>
                          <TableCell className="text-right tabular-nums">{formatNumber(e.failed_runs)}</TableCell>
                          <TableCell className="text-right tabular-nums">{formatPercent(e.error_rate)}</TableCell>
                        </TableRow>
                      ))}
                    </TableBody>
                  </Table>
                )}
              </SectionCard>

              <SectionCard title="Errors by code">
                {u.errors_by_code.length === 0 ? (
                  <EmptyState title="No errors" description="No AI errors in this period." />
                ) : (
                  <Table aria-label="Errors by code">
                    <TableHeader>
                      <TableRow>
                        <TableHead>Provider</TableHead>
                        <TableHead>Code</TableHead>
                        <TableHead className="text-right">Count</TableHead>
                      </TableRow>
                    </TableHeader>
                    <TableBody>
                      {u.errors_by_code.map((e) => (
                        <TableRow key={`${e.provider}/${e.error_code}`}>
                          <TableCell>{e.provider}</TableCell>
                          <TableCell className="font-mono text-xs">{e.error_code}</TableCell>
                          <TableCell className="text-right tabular-nums">{formatNumber(e.count)}</TableCell>
                        </TableRow>
                      ))}
                    </TableBody>
                  </Table>
                )}
              </SectionCard>
            </div>
          </div>
        )}
      </QueryState>
    </div>
  );
}
