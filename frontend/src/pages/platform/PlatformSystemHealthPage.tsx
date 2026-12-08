import { RefreshCw } from 'lucide-react';
import { QueryState, StatusBadge } from '../../components/platform/shared';
import { Button, Card, PageHeader } from '../../components/ui';
import { formatDateTime, humanize } from '../../lib/saFormat';
import { useSystemHealth } from '../../lib/saHooks';

const PROBE_LABELS: Record<string, string> = {
  fastapi: 'API server',
  supabase_db: 'Database',
  supabase_storage: 'File storage',
  redis: 'Redis',
  celery: 'Background workers',
  task_queue: 'Task queue',
  scheduler: 'Scheduler',
};

export default function PlatformSystemHealthPage() {
  const health = useSystemHealth();

  return (
    <div className="space-y-6">
      <PageHeader
        title="System health"
        description="Live checks of the platform's dependencies. Refreshes every 30 seconds."
        actions={
          <Button variant="outline" size="sm" onClick={() => void health.refetch()} loading={health.isFetching}>
            <RefreshCw className="h-3.5 w-3.5" />
            Check now
          </Button>
        }
      />
      <QueryState query={health} rows={5}>
        {(data) => (
          <div className="space-y-4">
            <div className="flex flex-wrap items-center gap-3">
              <span className="text-sm text-[var(--text-muted)]">Overall</span>
              <StatusBadge value={data.status} />
              <span className="text-xs text-[var(--text-subtle)]">Checked {formatDateTime(data.checked_at)}</span>
            </div>
            <section aria-label="Probes" className="grid gap-4 sm:grid-cols-2 lg:grid-cols-3">
              {data.probes.map((probe) => (
                <Card key={probe.name} className="p-4">
                  <div className="flex items-start justify-between gap-2">
                    <h2 className="text-sm font-semibold">{PROBE_LABELS[probe.name] ?? humanize(probe.name)}</h2>
                    <StatusBadge value={probe.status} />
                  </div>
                  <p className="mt-2 text-xs text-[var(--text-muted)]">
                    {probe.latency_ms === null ? 'No latency reported' : `${probe.latency_ms} ms`}
                  </p>
                  {probe.detail && <p className="mt-2 break-words text-xs text-[var(--text-subtle)]">{probe.detail}</p>}
                </Card>
              ))}
            </section>
          </div>
        )}
      </QueryState>
    </div>
  );
}
