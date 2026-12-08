import { useMemo, type ReactNode } from 'react';
import { Link, useNavigate } from 'react-router-dom';
import { useQuery } from '@tanstack/react-query';
import { Activity, Bot, ChevronRight, Plug, Plus, ShieldCheck, Workflow } from 'lucide-react';
import {
  Alert,
  Badge,
  Button,
  Card,
  PageHeader,
  PanelEmpty,
  PanelHeader,
  PanelLink,
  Skeleton,
  StatCard,
  StatGrid,
  StatusDot,
  type StatusTone,
} from '../components/kit';
import { RunOutcomeChart } from '../components/RunOutcomeChart';
import { getErrorMessage } from '../lib/api';
import { useConnections, type ConnectionStatus } from '../lib/connectionsApi';
import { useDepartments } from '../lib/departmentsApi';
import { useAllDeptWorkflows, type DeptWorkflowStatus } from '../lib/deptWorkflowsApi';
import { useActiveTenant, useCurrentTenant } from '../lib/hooks';
import { formatProvider } from '../lib/providers';
import { fetchPendingApprovals } from '../lib/reviewsApi';
import { fetchRuns } from '../lib/runsApi';
import { formatDuration, runTone, statusLabel, timeAgo } from '../lib/runStatus';
import { REGION_LABELS } from '../lib/types';

const ANALYTICS_RUN_LIMIT = 100;

const AI_STEP_LABELS: Record<string, string> = {
  agent: 'Agents',
  classify: 'Classifiers',
  extract: 'Extractors',
  retrieve: 'Knowledge retrievers',
};

const WORKFLOW_STATUS: Record<DeptWorkflowStatus, { label: string; tone: StatusTone }> = {
  active: { label: 'Active', tone: 'success' },
  in_review: { label: 'In review', tone: 'primary' },
  paused: { label: 'Paused', tone: 'warning' },
  draft: { label: 'Draft', tone: 'neutral' },
};

const CONNECTION_STATUS: Record<ConnectionStatus, { label: string; tone: StatusTone }> = {
  CONNECTED: { label: 'Connected', tone: 'success' },
  NEEDS_REAUTH: { label: 'Needs reauth', tone: 'danger' },
  ERROR: { label: 'Error', tone: 'danger' },
  RATE_LIMITED: { label: 'Rate limited', tone: 'warning' },
  REVOKED: { label: 'Disconnected', tone: 'neutral' },
};

const CONNECTION_ORDER: ConnectionStatus[] = [
  'ERROR',
  'NEEDS_REAUTH',
  'RATE_LIMITED',
  'REVOKED',
  'CONNECTED',
];

const ROW_LINK =
  'group flex items-center gap-3 px-4 py-3 transition-colors hover:bg-[var(--surface-muted)]/60 sm:px-5';

function PanelBody({
  loading,
  error,
  rows = 3,
  children,
}: {
  loading: boolean;
  error: unknown;
  rows?: number;
  children: ReactNode;
}) {
  if (loading) {
    return (
      <div className="space-y-2.5 p-4 sm:px-5" role="status" aria-label="Loading">
        {Array.from({ length: rows }, (_, i) => (
          <Skeleton key={i} className="h-10 w-full" />
        ))}
      </div>
    );
  }
  if (error) {
    return (
      <div className="p-4 sm:px-5">
        <Alert kind="error">{getErrorMessage(error)}</Alert>
      </div>
    );
  }
  return <>{children}</>;
}

export default function DashboardPage() {
  const navigate = useNavigate();
  const { active } = useActiveTenant();
  const tenant = useCurrentTenant(active?.id);
  const workflowsQuery = useAllDeptWorkflows();
  const connectionsQuery = useConnections();
  const { data: departments } = useDepartments();

  const recentRunsQuery = useQuery({
    queryKey: ['runs', 'recent', active?.id],
    queryFn: () => fetchRuns({ excludeLegacy: true }),
    enabled: Boolean(active?.id),
    refetchInterval: 10000,
  });

  const analyticsQuery = useQuery({
    queryKey: ['runs', 'analytics', active?.id],
    queryFn: () => fetchRuns({ excludeLegacy: true, limit: ANALYTICS_RUN_LIMIT }),
    enabled: Boolean(active?.id),
    refetchInterval: 60000,
  });

  const approvalsQuery = useQuery({
    queryKey: ['reviews', 'open', active?.id],
    queryFn: () => fetchPendingApprovals(),
    enabled: Boolean(active?.id),
    refetchInterval: 15000,
  });

  const workflows = useMemo(() => workflowsQuery.data ?? [], [workflowsQuery.data]);
  const connections = connectionsQuery.data ?? [];
  const departmentNames = useMemo(
    () => new Map((departments ?? []).map((d) => [d.id, d.name])),
    [departments],
  );

  const countBy = (status: DeptWorkflowStatus) =>
    workflows.filter((w) => w.status === status).length;
  const activeWorkflows = countBy('active');
  const workflowSummary = [
    `${activeWorkflows} published`,
    ...(countBy('in_review') > 0 ? [`${countBy('in_review')} in review`] : []),
    ...(countBy('paused') > 0 ? [`${countBy('paused')} paused`] : []),
    `${countBy('draft')} draft`,
  ].join(', ');

  const connectedCount = connections.filter((c) => c.status === 'CONNECTED').length;
  const unhealthyCount = connections.filter(
    (c) => c.status === 'ERROR' || c.status === 'NEEDS_REAUTH' || c.status === 'RATE_LIMITED',
  ).length;
  const connectionHealth = CONNECTION_ORDER.flatMap((status) =>
    connections.filter((c) => c.status === status),
  );

  const approvals = approvalsQuery.data?.items ?? [];
  const pendingCount = approvalsQuery.data?.total ?? approvals.length;

  const recentRuns = (recentRunsQuery.data ?? []).filter((r) => r.department_id !== null);
  const analyticsRuns = useMemo(
    () => (analyticsQuery.data ?? []).filter((r) => r.department_id !== null),
    [analyticsQuery.data],
  );
  const runsTruncated = (analyticsQuery.data?.length ?? 0) >= ANALYTICS_RUN_LIMIT;
  const totalRuns = analyticsRuns.length;
  const succeededRuns = analyticsRuns.filter((r) => runTone(r.status) === 'success').length;
  const successRate = totalRuns > 0 ? Math.round((succeededRuns / totalRuns) * 100) : null;

  const aiSteps = useMemo(() => {
    const counts = new Map<string, number>();
    for (const workflow of workflows) {
      if (workflow.status !== 'active') continue;
      for (const node of workflow.definition?.nodes ?? []) {
        if (AI_STEP_LABELS[node.type]) counts.set(node.type, (counts.get(node.type) ?? 0) + 1);
      }
    }
    return counts;
  }, [workflows]);
  const aiStepTotal = [...aiSteps.values()].reduce((sum, n) => sum + n, 0);
  const aiTokens = analyticsRuns.reduce((sum, r) => sum + (Number(r.total_tokens) || 0), 0);
  const aiCost = analyticsRuns.reduce((sum, r) => sum + (Number(r.cost_usd) || 0), 0);

  const canCreateWorkflow =
    active?.role === 'owner' ||
    active?.role === 'admin' ||
    active?.role === 'builder' ||
    (departments ?? []).some(
      (d) => d.my_effective_role === 'admin' || d.my_effective_role === 'builder',
    );
  const canManageConnectors = active?.role === 'owner' || active?.role === 'admin';

  const runScope = runsTruncated ? `Latest ${totalRuns} runs` : 'Last 14 days';

  return (
    <div className="space-y-6">
      <PageHeader
        title="Overview"
        description={
          active?.name
            ? `Workflows, approvals and connectors across ${active.name}.`
            : 'Workflows, approvals and connectors across your company.'
        }
        actions={
          <>
            {canManageConnectors && (
              <Button variant="secondary" onClick={() => navigate('/connectors')}>
                <Plug className="h-4 w-4" />
                Manage connectors
              </Button>
            )}
            {canCreateWorkflow && (
              <Button onClick={() => navigate('/departments')}>
                <Plus className="h-4 w-4" />
                New workflow
              </Button>
            )}
          </>
        }
      />

      <StatGrid>
        <StatCard
          title="Active workflows"
          value={workflowsQuery.isLoading || workflowsQuery.isError ? '–' : activeWorkflows}
          subtitle={workflowsQuery.isError ? 'Could not load workflows' : workflowSummary}
          icon={Workflow}
        />
        <StatCard
          title="Run success rate"
          value={
            analyticsQuery.isLoading || analyticsQuery.isError || successRate === null
              ? '–'
              : `${successRate}%`
          }
          subtitle={
            analyticsQuery.isError
              ? 'Could not load runs'
              : totalRuns > 0
                ? `${succeededRuns} of ${totalRuns} runs passed`
                : 'No runs yet'
          }
          icon={Activity}
        />
        <StatCard
          title="Connected services"
          value={connectionsQuery.isLoading || connectionsQuery.isError ? '–' : connectedCount}
          subtitle={
            connectionsQuery.isError
              ? 'Could not load connections'
              : unhealthyCount > 0
                ? `${unhealthyCount} of ${connections.length} need attention`
                : `${connections.length} configured`
          }
          icon={Plug}
        />
        <StatCard
          title="Waiting on people"
          value={
            approvalsQuery.isLoading || approvalsQuery.isError
              ? '–'
              : pendingCount > 0
                ? `${pendingCount} Pending`
                : 'None'
          }
          subtitle={
            approvalsQuery.isError ? 'Could not load approvals' : 'Approval gates across departments'
          }
          icon={ShieldCheck}
        />
      </StatGrid>

      <div className="grid grid-cols-1 items-start gap-6 lg:grid-cols-3">
        <div className="min-w-0 space-y-6 lg:col-span-2">
          <Card className="overflow-hidden">
            <PanelHeader title="Workflow runs" description={totalRuns > 0 ? runScope : undefined} />
            <PanelBody loading={analyticsQuery.isLoading} error={analyticsQuery.error} rows={4}>
              {totalRuns > 0 ? (
                <RunOutcomeChart runs={analyticsRuns} truncated={runsTruncated} />
              ) : (
                <PanelEmpty icon={Activity} title="No runs yet">
                  Once a workflow runs, its daily results show up here.
                </PanelEmpty>
              )}
            </PanelBody>
          </Card>

          <Card className="overflow-hidden">
            <PanelHeader title="Recent activity" />
            <PanelBody loading={recentRunsQuery.isLoading} error={recentRunsQuery.error} rows={5}>
              {recentRuns.length > 0 ? (
                <ul className="divide-y divide-[var(--border)]">
                  {recentRuns.slice(0, 8).map((run) => {
                    const tone = runTone(run.status);
                    const duration = formatDuration(run.started_at, run.finished_at);
                    return (
                      <li key={run.id}>
                        <Link to={`/departments/${run.department_id}`} className={ROW_LINK}>
                          <StatusDot tone={tone} pulse={run.status === 'running'} />
                          <div className="min-w-0 flex-1">
                            <p className="truncate text-sm font-medium text-[var(--text)]">
                              {run.workflow_name || `Run ${run.id.slice(0, 8)}`}
                            </p>
                            <p className="truncate text-xs text-[var(--text-subtle)]">
                              {[
                                run.department_id && departmentNames.get(run.department_id),
                                statusLabel(run.trigger_source),
                                duration,
                              ]
                                .filter(Boolean)
                                .join(' · ')}
                            </p>
                          </div>
                          <span className="hidden text-xs tabular-nums text-[var(--text-subtle)] sm:inline">
                            {timeAgo(run.finished_at ?? run.started_at)}
                          </span>
                          <Badge variant={tone}>{statusLabel(run.status)}</Badge>
                        </Link>
                      </li>
                    );
                  })}
                </ul>
              ) : (
                <PanelEmpty icon={Activity} title="No activity yet">
                  Workflow runs appear here as they happen.
                </PanelEmpty>
              )}
            </PanelBody>
          </Card>

          <Card className="overflow-hidden">
            <PanelHeader
              title="Workflows"
              count={workflows.length > 0 ? workflows.length : undefined}
              action={<PanelLink to="/departments">View departments</PanelLink>}
            />
            <PanelBody loading={workflowsQuery.isLoading} error={workflowsQuery.error}>
              {workflows.length > 0 ? (
                <ul className="divide-y divide-[var(--border)]">
                  {workflows.slice(0, 6).map((workflow) => {
                    const status = WORKFLOW_STATUS[workflow.status] ?? WORKFLOW_STATUS.draft;
                    return (
                      <li key={workflow.id}>
                        <Link
                          to={`/departments/${workflow.department_id}/workflows/${workflow.id}`}
                          className={ROW_LINK}
                        >
                          <div className="min-w-0 flex-1">
                            <p className="truncate text-sm font-medium text-[var(--text)]">
                              {workflow.name}
                            </p>
                            <p className="truncate text-xs text-[var(--text-subtle)]">
                              {workflow.description || 'No description'}
                            </p>
                          </div>
                          <span className="text-xs tabular-nums text-[var(--text-subtle)]">
                            v{workflow.version}
                          </span>
                          <Badge variant={status.tone}>{status.label}</Badge>
                          <ChevronRight className="h-4 w-4 shrink-0 text-[var(--text-subtle)]" />
                        </Link>
                      </li>
                    );
                  })}
                </ul>
              ) : (
                <PanelEmpty
                  icon={Workflow}
                  title="No workflows yet"
                  action={
                    canCreateWorkflow ? (
                      <Button size="sm" onClick={() => navigate('/departments')}>
                        Create workflow
                      </Button>
                    ) : undefined
                  }
                >
                  Open a department to build the first one.
                </PanelEmpty>
              )}
            </PanelBody>
          </Card>
        </div>

        <div className="min-w-0 space-y-6">
          <Card className="overflow-hidden">
            <PanelHeader
              title="Pending approvals"
              count={approvalsQuery.data ? pendingCount : undefined}
            />
            <PanelBody loading={approvalsQuery.isLoading} error={approvalsQuery.error} rows={2}>
              {approvals.length > 0 ? (
                <ul className="divide-y divide-[var(--border)]">
                  {approvals.slice(0, 5).map((item) => (
                    <li key={item.id}>
                      <Link
                        to={`/departments/${item.department_id}?tab=approvals`}
                        className={ROW_LINK}
                      >
                        <StatusDot tone="warning" />
                        <div className="min-w-0 flex-1">
                          <p className="truncate text-sm font-medium text-[var(--text)]">
                            {item.title ||
                              item.workflow_name ||
                              item.risk_reason ||
                              `Gate ${item.node_id ?? item.id.slice(0, 8)}`}
                          </p>
                          <p className="truncate text-xs text-[var(--text-subtle)]">
                            {[
                              item.department_name,
                              item.required_role && `Needs ${item.required_role}`,
                              timeAgo(item.created_at),
                            ]
                              .filter(Boolean)
                              .join(' · ')}
                          </p>
                        </div>
                        <ChevronRight className="h-4 w-4 shrink-0 text-[var(--text-subtle)]" />
                      </Link>
                    </li>
                  ))}
                </ul>
              ) : (
                <PanelEmpty icon={ShieldCheck} title="Nothing to approve">
                  Steps that need a person will wait here.
                </PanelEmpty>
              )}
            </PanelBody>
          </Card>

          <Card className="overflow-hidden">
            <PanelHeader title="AI workers" description="AI steps in active workflows" />
            <PanelBody loading={workflowsQuery.isLoading} error={workflowsQuery.error} rows={2}>
              {aiStepTotal > 0 ? (
                <dl className="space-y-2 px-4 py-3.5 text-[13px] sm:px-5">
                  {Object.entries(AI_STEP_LABELS)
                    .filter(([type]) => aiSteps.has(type))
                    .map(([type, label]) => (
                      <div key={type} className="flex justify-between gap-3">
                        <dt className="text-[var(--text-muted)]">{label}</dt>
                        <dd className="font-medium tabular-nums text-[var(--text)]">
                          {aiSteps.get(type)}
                        </dd>
                      </div>
                    ))}
                </dl>
              ) : (
                <PanelEmpty icon={Bot} title="No AI steps running">
                  Activate a workflow that has an agent, classifier or extractor.
                </PanelEmpty>
              )}
            </PanelBody>
            {totalRuns > 0 && (
              <dl className="grid grid-cols-2 gap-px border-t border-[var(--border)] bg-[var(--border)] text-[13px]">
                <div className="bg-[var(--surface)] px-4 py-3 sm:px-5">
                  <dt className="text-xs text-[var(--text-subtle)]">Tokens used</dt>
                  <dd className="mt-0.5 font-medium tabular-nums text-[var(--text)]">
                    {aiTokens.toLocaleString()}
                  </dd>
                </div>
                <div className="bg-[var(--surface)] px-4 py-3 sm:px-5">
                  <dt className="text-xs text-[var(--text-subtle)]">AI spend</dt>
                  <dd className="mt-0.5 font-medium tabular-nums text-[var(--text)]">
                    ${aiCost.toFixed(4)}
                  </dd>
                </div>
                <p className="col-span-2 bg-[var(--surface)] px-4 py-3 text-xs text-[var(--text-subtle)] sm:px-5">
                  Across the latest {totalRuns} {totalRuns === 1 ? 'run' : 'runs'}
                </p>
              </dl>
            )}
          </Card>

          <Card className="overflow-hidden">
            <PanelHeader
              title="Connector health"
              action={<PanelLink to="/connectors">View all</PanelLink>}
            />
            <PanelBody loading={connectionsQuery.isLoading} error={connectionsQuery.error} rows={2}>
              {connectionHealth.length > 0 ? (
                <ul className="divide-y divide-[var(--border)]">
                  {connectionHealth.slice(0, 6).map((conn) => {
                    const status = CONNECTION_STATUS[conn.status] ?? {
                      label: statusLabel(conn.status),
                      tone: 'neutral' as const,
                    };
                    return (
                      <li key={conn.id} className="flex items-center gap-3 px-4 py-2.5 sm:px-5">
                        <div className="min-w-0 flex-1">
                          <p className="truncate text-[13px] font-medium text-[var(--text)]">
                            {formatProvider(conn.provider)}
                          </p>
                          <p className="truncate text-xs text-[var(--text-subtle)]">
                            {conn.external_account_id}
                          </p>
                        </div>
                        <span className="inline-flex shrink-0 items-center gap-1.5 text-xs text-[var(--text-muted)]">
                          <StatusDot tone={status.tone} />
                          {status.label}
                        </span>
                      </li>
                    );
                  })}
                </ul>
              ) : (
                <PanelEmpty icon={Plug} title="No connectors">
                  Connect a mailbox or app to trigger workflows.
                </PanelEmpty>
              )}
            </PanelBody>
          </Card>

          <Card className="overflow-hidden">
            <PanelHeader title="Company" />
            <PanelBody loading={Boolean(tenant.isPending)} error={tenant.error} rows={2}>
              {tenant.data && (
                <dl className="space-y-2 px-4 py-3.5 text-[13px] sm:px-5">
                  {[
                    ['Name', tenant.data.name],
                    ['Region', REGION_LABELS[tenant.data.region] || tenant.data.region],
                    ['Plan', statusLabel(tenant.data.plan)],
                    ['Your role', tenant.data.role === 'viewer' ? 'Member' : statusLabel(tenant.data.role)],
                  ].map(([label, value]) => (
                    <div key={label} className="flex justify-between gap-3">
                      <dt className="text-[var(--text-muted)]">{label}</dt>
                      <dd className="truncate font-medium text-[var(--text)]">{value}</dd>
                    </div>
                  ))}
                </dl>
              )}
            </PanelBody>
          </Card>
        </div>
      </div>
    </div>
  );
}
