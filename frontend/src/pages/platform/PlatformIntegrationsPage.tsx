import { Link } from 'react-router-dom';
import { QueryState, SectionCard, StatusBadge } from '../../components/platform/shared';
import {
  Badge,
  Button,
  Card,
  EmptyState,
  PageHeader,
  Table,
  TableBody,
  TableCell,
  TableHead,
  TableHeader,
  TableRow,
} from '../../components/ui';
import { formatDateTime, formatNumber, humanize } from '../../lib/saFormat';
import { useIntegrations } from '../../lib/saHooks';

export default function PlatformIntegrationsPage() {
  const integrations = useIntegrations();

  return (
    <div className="space-y-6">
      <PageHeader
        title="Integrations"
        description="Connection health per provider across every company."
        actions={
          <Button variant="outline" size="sm" onClick={() => void integrations.refetch()} loading={integrations.isFetching}>
            Refresh
          </Button>
        }
      />
      <QueryState query={integrations} rows={5}>
        {(data) => (
          <div className="space-y-6">
            <section aria-label="Providers" className="grid gap-4 sm:grid-cols-2 lg:grid-cols-3">
              {data.providers.map((p) => (
                <Card key={p.provider} className="p-4">
                  <div className="flex items-start justify-between gap-2">
                    <div>
                      <h2 className="text-sm font-semibold">{humanize(p.provider)}</h2>
                      <p className="mt-0.5 text-xs text-[var(--text-muted)]">
                        {formatNumber(p.total)} connection{p.total === 1 ? '' : 's'}
                      </p>
                    </div>
                    {p.failing > 0 ? (
                      <Badge variant="danger" size="xs">
                        {formatNumber(p.failing)} failing
                      </Badge>
                    ) : (
                      <Badge variant="success" size="xs">
                        OK
                      </Badge>
                    )}
                  </div>
                  <div className="mt-3 flex flex-wrap gap-1.5">
                    {Object.entries(p.status_counts).map(([status, count]) => (
                      <span key={status} className="inline-flex items-center gap-1 text-xs text-[var(--text-muted)]">
                        <StatusBadge value={status} />
                        <span className="tabular-nums">{formatNumber(count)}</span>
                      </span>
                    ))}
                  </div>
                  <p className="mt-3 text-xs text-[var(--text-subtle)]">
                    Last check: {formatDateTime(p.last_health_check_at)}
                  </p>
                </Card>
              ))}
            </section>

            <SectionCard title="Failing connections" description="Error text is redacted by the server.">
              {data.failing_connections.length === 0 ? (
                <EmptyState title="Nothing failing" description="Every connection is healthy." />
              ) : (
                <Table aria-label="Failing connections">
                  <TableHeader>
                    <TableRow>
                      <TableHead>Company</TableHead>
                      <TableHead>Provider</TableHead>
                      <TableHead>Status</TableHead>
                      <TableHead>Error</TableHead>
                      <TableHead>Last check</TableHead>
                    </TableRow>
                  </TableHeader>
                  <TableBody>
                    {data.failing_connections.map((c) => (
                      <TableRow key={c.id}>
                        <TableCell>
                          <Link
                            to={`/platform/companies/${c.tenant_id}`}
                            className="font-medium hover:text-[var(--primary)] hover:underline"
                          >
                            {c.tenant_name}
                          </Link>
                        </TableCell>
                        <TableCell>{humanize(c.provider)}</TableCell>
                        <TableCell>
                          <StatusBadge value={c.status} />
                        </TableCell>
                        <TableCell className="max-w-md truncate text-[var(--text-muted)]" title={c.last_error ?? undefined}>
                          {c.last_error ?? '-'}
                        </TableCell>
                        <TableCell className="whitespace-nowrap text-[var(--text-muted)]">
                          {formatDateTime(c.last_health_check_at)}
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
