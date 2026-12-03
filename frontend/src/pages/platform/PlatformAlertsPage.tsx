import { useState } from 'react';
import { Link } from 'react-router-dom';
import { Pagination, QueryState, ReasonDialog, SectionCard } from '../../components/platform/shared';
import {
  Badge,
  Button,
  EmptyState,
  PageHeader,
  Select,
  Table,
  TableBody,
  TableCell,
  TableHead,
  TableHeader,
  TableRow,
  useToast,
} from '../../components/ui';
import { getErrorMessage } from '../../lib/api';
import { alertDetail, alertLabel, formatDateTime, humanize } from '../../lib/saFormat';
import { useAcknowledgeAlert, usePlatformAlerts } from '../../lib/saHooks';
import type { PlatformAlert } from '../../lib/saTypes';

/** Where the operator can act on an alert. */
const ACTION_PAGES: Record<string, { to: string; label: string }> = {
  run_queued_stuck: { to: '/platform/operations', label: 'Operations' },
  run_running_stuck: { to: '/platform/operations', label: 'Operations' },
  storage_cleanup_dead: { to: '/platform/operations', label: 'Operations' },
  ai_override_active: { to: '/platform/operations', label: 'Operations' },
  failure_spike: { to: '/platform/workflows', label: 'Workflows' },
  connector_failing: { to: '/platform/integrations', label: 'Integrations' },
  beat_down: { to: '/platform/system-health', label: 'System health' },
  worker_down: { to: '/platform/system-health', label: 'System health' },
  redis_down: { to: '/platform/system-health', label: 'System health' },
  queue_backlog: { to: '/platform/system-health', label: 'System health' },
  login_attack: { to: '/platform/security-logs?action=superadmin.login_failed', label: 'Security logs' },
  refresh_reuse: { to: '/platform/security-logs?action=superadmin.refresh_reuse_detected', label: 'Security logs' },
};

export default function PlatformAlertsPage() {
  const [page, setPage] = useState(1);
  const [status, setStatus] = useState('');
  const [severity, setSeverity] = useState('');
  const [target, setTarget] = useState<PlatformAlert | null>(null);
  const alerts = usePlatformAlerts({ page, status, severity });
  const acknowledge = useAcknowledgeAlert();
  const { toast } = useToast();

  return (
    <div className="space-y-6">
      <PageHeader
        title="Alerts"
        description="Checked every minute. An alert closes by itself when its cause is gone."
      />
      <SectionCard
        title="Platform alerts"
        actions={
          <div className="flex gap-3">
            <div className="w-40">
              <Select
                label="Status"
                value={status}
                onChange={(event) => {
                  setStatus(event.target.value);
                  setPage(1);
                }}
              >
                <option value="">Active</option>
                <option value="open">Open</option>
                <option value="acknowledged">Acknowledged</option>
                <option value="resolved">Resolved</option>
              </Select>
            </div>
            <div className="w-40">
              <Select
                label="Severity"
                value={severity}
                onChange={(event) => {
                  setSeverity(event.target.value);
                  setPage(1);
                }}
              >
                <option value="">All</option>
                <option value="critical">Critical</option>
                <option value="warning">Warning</option>
              </Select>
            </div>
          </div>
        }
      >
        <QueryState query={alerts} rows={6}>
          {(data) => (
            <>
              {data.items.length === 0 ? (
                <EmptyState title="No alerts" description="Nothing matches these filters." />
              ) : (
                <Table aria-label="Platform alerts">
                  <TableHeader>
                    <TableRow>
                      <TableHead>Severity</TableHead>
                      <TableHead>Alert</TableHead>
                      <TableHead>Company</TableHead>
                      <TableHead>Status</TableHead>
                      <TableHead>Since</TableHead>
                      <TableHead className="text-right">Action</TableHead>
                    </TableRow>
                  </TableHeader>
                  <TableBody>
                    {data.items.map((alert) => {
                      const link = ACTION_PAGES[alert.kind];
                      return (
                        <TableRow key={alert.id}>
                          <TableCell>
                            <Badge variant={alert.severity === 'critical' ? 'danger' : 'warning'} size="xs">
                              {humanize(alert.severity)}
                            </Badge>
                          </TableCell>
                          <TableCell>
                            <div className="font-medium">{alertLabel(alert.kind)}</div>
                            <div className="text-xs text-[var(--text-muted)]">
                              {alertDetail(alert)}
                              {link && (
                                <>
                                  {' '}
                                  <Link to={link.to} className="underline hover:text-[var(--primary)]">
                                    {link.label}
                                  </Link>
                                </>
                              )}
                            </div>
                          </TableCell>
                          <TableCell>
                            {alert.tenant_id ? (
                              <Link
                                to={`/platform/companies/${alert.tenant_id}`}
                                className="hover:text-[var(--primary)] hover:underline"
                              >
                                {alert.tenant_name ?? 'Company'}
                              </Link>
                            ) : (
                              '-'
                            )}
                          </TableCell>
                          <TableCell>
                            <Badge variant={alert.status === 'open' ? 'danger' : 'neutral'} size="xs">
                              {humanize(alert.status)}
                            </Badge>
                          </TableCell>
                          <TableCell className="whitespace-nowrap text-[var(--text-muted)]">
                            {formatDateTime(alert.first_seen_at)}
                          </TableCell>
                          <TableCell className="text-right">
                            {alert.status === 'open' && (
                              <Button
                                variant="outline"
                                size="sm"
                                onClick={() => {
                                  acknowledge.reset();
                                  setTarget(alert);
                                }}
                              >
                                Acknowledge
                              </Button>
                            )}
                          </TableCell>
                        </TableRow>
                      );
                    })}
                  </TableBody>
                </Table>
              )}
              <Pagination page={data.page} pageSize={data.page_size} total={data.total} onPage={setPage} />
            </>
          )}
        </QueryState>
      </SectionCard>
      {target && (
        <ReasonDialog
          open
          onOpenChange={(open) => {
            if (!open) setTarget(null);
          }}
          title="Acknowledge alert"
          description={`${alertLabel(target.kind)}. This hides it from the banner and badge; it does not fix the cause.`}
          confirmLabel="Acknowledge"
          variant="primary"
          reasonRequired
          loading={acknowledge.isPending}
          error={acknowledge.isError ? getErrorMessage(acknowledge.error) : null}
          onSubmit={(reason) => {
            if (!reason) return;
            acknowledge.mutate(
              { id: target.id, reason },
              {
                onSuccess: () => {
                  setTarget(null);
                  toast({ variant: 'success', title: 'Alert acknowledged' });
                },
              },
            );
          }}
        />
      )}
    </div>
  );
}
