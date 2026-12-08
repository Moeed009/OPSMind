import { Activity, AlertTriangle, Building2, Coins, HardDrive, Layers, Users, Workflow } from 'lucide-react';
import { Link } from 'react-router-dom';
import { QueryState, StatCard } from '../../components/platform/shared';
import { Button, PageHeader } from '../../components/ui';
import { useOverview } from '../../lib/saHooks';
import { formatBytes, formatNumber, formatPercent, formatUsd } from '../../lib/saFormat';

export default function PlatformOverviewPage() {
  const overview = useOverview();

  return (
    <div className="space-y-6">
      <PageHeader
        title="Overview"
        description="Platform-wide numbers across every company."
        actions={
          <Button variant="outline" size="sm" onClick={() => void overview.refetch()} loading={overview.isFetching}>
            Refresh
          </Button>
        }
      />
      <QueryState query={overview} rows={6}>
        {(o) => {
          const finished30d = o.runs_succeeded_30d + o.runs_failed_30d;
          const failureRate = finished30d === 0 ? 0 : o.runs_failed_30d / finished30d;
          return (
            <div className="space-y-6">
              <section aria-label="Companies" className="space-y-3">
                <h2 className="font-mono text-[11px] font-medium uppercase tracking-[0.1em] text-[var(--text-subtle)]">Companies</h2>
                <div className="grid grid-cols-2 gap-4 lg:grid-cols-4">
                  <StatCard label="Total" value={formatNumber(o.companies_total)} icon={Building2} />
                  <StatCard label="Active" value={formatNumber(o.companies_active)} tone="success" />
                  <StatCard
                    label="Suspended"
                    value={formatNumber(o.companies_suspended)}
                    tone={o.companies_suspended > 0 ? 'warning' : 'neutral'}
                    hint={
                      o.companies_suspended > 0 ? (
                        <Link className="text-[var(--primary)] hover:underline" to="/platform/companies?status=suspended">
                          Review
                        </Link>
                      ) : undefined
                    }
                  />
                  <StatCard
                    label="Soft-deleted"
                    value={formatNumber(o.companies_soft_deleted)}
                    tone={o.companies_soft_deleted > 0 ? 'danger' : 'neutral'}
                    hint={
                      o.companies_soft_deleted > 0 ? (
                        <Link
                          className="text-[var(--primary)] hover:underline"
                          to="/platform/companies?status=soft_deleted"
                        >
                          Review
                        </Link>
                      ) : undefined
                    }
                  />
                </div>
              </section>

              <section aria-label="Usage" className="space-y-3">
                <h2 className="font-mono text-[11px] font-medium uppercase tracking-[0.1em] text-[var(--text-subtle)]">Usage</h2>
                <div className="grid grid-cols-2 gap-4 lg:grid-cols-4">
                  <StatCard
                    label="Users"
                    value={formatNumber(o.users_total)}
                    hint={`${formatNumber(o.users_active)} active`}
                    icon={Users}
                  />
                  <StatCard label="Departments" value={formatNumber(o.departments_total)} icon={Layers} />
                  <StatCard
                    label="Workflows"
                    value={formatNumber(o.workflows_total)}
                    hint={`${formatNumber(o.workflows_published)} published`}
                    icon={Workflow}
                  />
                  <StatCard label="Stored files" value={formatBytes(o.storage_bytes)} icon={HardDrive} />
                </div>
              </section>

              <section aria-label="Last 30 days" className="space-y-3">
                <h2 className="font-mono text-[11px] font-medium uppercase tracking-[0.1em] text-[var(--text-subtle)]">
                  Runs and AI this month
                </h2>
                <div className="grid grid-cols-2 gap-4 lg:grid-cols-4">
                  <StatCard
                    label="Runs succeeded (30d)"
                    value={formatNumber(o.runs_succeeded_30d)}
                    icon={Activity}
                    tone="success"
                  />
                  <StatCard
                    label="Runs failed (30d)"
                    value={formatNumber(o.runs_failed_30d)}
                    icon={AlertTriangle}
                    tone={o.runs_failed_30d > 0 ? 'danger' : 'neutral'}
                    hint={`${formatPercent(failureRate)} failure rate`}
                  />
                  <StatCard label="AI tokens (month)" value={formatNumber(o.ai_tokens_month)} />
                  <StatCard label="AI cost (month)" value={formatUsd(o.ai_cost_usd_month)} icon={Coins} />
                </div>
              </section>
            </div>
          );
        }}
      </QueryState>
    </div>
  );
}
