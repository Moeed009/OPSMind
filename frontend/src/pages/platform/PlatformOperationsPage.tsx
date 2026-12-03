import type { UseQueryResult } from '@tanstack/react-query';
import { useState, type ReactNode } from 'react';
import { Link } from 'react-router-dom';
import { Pagination, QueryState, ReasonDialog, SectionCard, StatusBadge } from '../../components/platform/shared';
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
  Tabs,
  TabsContent,
  TabsList,
  TabsTrigger,
  useToast,
} from '../../components/ui';
import { getErrorMessage } from '../../lib/api';
import { AI_MODE_LABELS, formatDateTime, humanize } from '../../lib/saFormat';
import {
  AI_OFF_PHRASE,
  useAiControl,
  useOpsAction,
  useOpsConnections,
  useOpsRuns,
  useOpsWorkflows,
  useStorageJobs,
} from '../../lib/saHooks';
import type { AiMode, OpsRun, OpsTarget, Paginated } from '../../lib/saTypes';

type Act = (target: OpsTarget, subject: string) => void;

const FINISHED = new Set(['completed', 'succeeded', 'failed', 'cancelled']);
const RUN_STATUSES = [
  'queued',
  'running',
  'waiting_approval',
  'waiting_human',
  'waiting_timer',
  'needs_review',
  'retrying',
  'completed',
  'succeeded',
  'failed',
  'cancelled',
];

const DIALOGS: Record<OpsTarget['action'], { title: string; description: string; confirm: string; danger: boolean }> = {
  cancel: {
    title: 'Cancel run',
    description:
      'The run stops before its next step. A step already in progress finishes first, and actions already taken are not undone.',
    confirm: 'Cancel run',
    danger: true,
  },
  pause: {
    title: 'Pause workflow',
    description:
      'No new runs can start and the company cannot resume it. Runs already in progress continue; cancel them separately.',
    confirm: 'Pause workflow',
    danger: true,
  },
  resume: {
    title: 'Resume workflow',
    description: 'Lifts the platform pause. The company, department, plan and connectors are checked first.',
    confirm: 'Resume workflow',
    danger: false,
  },
  poll: {
    title: 'Poll connection now',
    description: 'Queues one poll. New events may start workflow runs.',
    confirm: 'Poll now',
    danger: false,
  },
  retry: {
    title: 'Retry file deletion',
    description: 'Starts a new round of automatic attempts.',
    confirm: 'Retry',
    danger: false,
  },
  set: {
    title: 'Change AI provider mode',
    description: 'Applies to every company from the next AI step, without a restart. Calls in progress finish.',
    confirm: 'Change mode',
    danger: true,
  },
};

function doneMessage(action: OpsTarget['action'], state?: string): string {
  switch (action) {
    case 'cancel':
      return state === 'cancelled' ? 'Run cancelled' : 'Cancellation requested';
    case 'pause':
      return 'Workflow paused';
    case 'resume':
      return state === 'active' ? 'Workflow resumed' : 'Platform pause lifted; the workflow is still not active';
    case 'poll':
      return 'Poll queued';
    case 'retry':
      return 'Retry scheduled';
    case 'set':
      return 'AI mode changed';
  }
}

export default function PlatformOperationsPage() {
  const [pending, setPending] = useState<{ target: OpsTarget; subject: string } | null>(null);
  const action = useOpsAction();
  const { toast } = useToast();

  const act: Act = (target, subject) => {
    action.reset();
    setPending({ target, subject });
  };

  const dialog = pending && DIALOGS[pending.target.action];

  return (
    <div className="space-y-6">
      <PageHeader
        title="Operations"
        description="Emergency controls. Every action needs a reason and is recorded in the security log."
      />
      <Tabs defaultValue="runs">
        <TabsList>
          <TabsTrigger value="runs">Runs</TabsTrigger>
          <TabsTrigger value="workflows">Workflows</TabsTrigger>
          <TabsTrigger value="connections">Connections</TabsTrigger>
          <TabsTrigger value="ai">AI provider</TabsTrigger>
          <TabsTrigger value="storage">Storage</TabsTrigger>
        </TabsList>
        <TabsContent value="runs">
          <RunsTab act={act} />
        </TabsContent>
        <TabsContent value="workflows">
          <WorkflowsTab act={act} />
        </TabsContent>
        <TabsContent value="connections">
          <ConnectionsTab act={act} />
        </TabsContent>
        <TabsContent value="ai">
          <AiTab act={act} />
        </TabsContent>
        <TabsContent value="storage">
          <StorageTab act={act} />
        </TabsContent>
      </Tabs>
      {pending && dialog && (
        <ReasonDialog
          open
          onOpenChange={(open) => {
            if (!open) setPending(null);
          }}
          title={dialog.title}
          description={`${pending.subject}. ${dialog.description}`}
          confirmLabel={dialog.confirm}
          variant={dialog.danger ? 'danger' : 'primary'}
          reasonRequired
          confirmPhrase={pending.target.id === 'all_off' ? AI_OFF_PHRASE : undefined}
          loading={action.isPending}
          error={action.isError ? getErrorMessage(action.error) : null}
          onSubmit={(reason) => {
            if (!reason) return;
            action.mutate(
              { target: pending.target, reason },
              {
                onSuccess: (result) => {
                  setPending(null);
                  toast({ variant: 'success', title: doneMessage(pending.target.action, result.state) });
                },
              },
            );
          }}
        />
      )}
    </div>
  );
}

function ListCard<T>({
  title,
  description,
  query,
  columns,
  empty,
  onPage,
  actions,
  row,
}: {
  title: string;
  description: string;
  query: UseQueryResult<Paginated<T>>;
  columns: string[];
  empty: string;
  onPage: (page: number) => void;
  actions?: ReactNode;
  row: (item: T) => ReactNode;
}) {
  return (
    <SectionCard title={title} description={description} actions={actions}>
      <QueryState query={query} rows={6}>
        {(data) => (
          <>
            {data.items.length === 0 ? (
              <EmptyState title={empty} description="Nothing to show here." />
            ) : (
              <Table aria-label={title}>
                <TableHeader>
                  <TableRow>
                    {columns.map((c) => (
                      <TableHead key={c}>{c}</TableHead>
                    ))}
                    <TableHead className="text-right">Action</TableHead>
                  </TableRow>
                </TableHeader>
                <TableBody>{data.items.map(row)}</TableBody>
              </Table>
            )}
            <Pagination page={data.page} pageSize={data.page_size} total={data.total} onPage={onPage} />
          </>
        )}
      </QueryState>
    </SectionCard>
  );
}

function CompanyCell({ id, name }: { id: string; name: string }) {
  return (
    <TableCell>
      <Link to={`/platform/companies/${id}`} className="font-medium hover:text-[var(--primary)] hover:underline">
        {name}
      </Link>
    </TableCell>
  );
}

function RunAction({ run, act }: { run: OpsRun; act: Act }) {
  if (FINISHED.has(run.status)) return null;
  if (run.cancel_requested_at) return <span className="text-xs text-[var(--text-muted)]">Cancelling…</span>;
  return (
    <Button
      variant="danger"
      size="sm"
      onClick={() =>
        act(
          { kind: 'runs', id: run.run_id, action: 'cancel' },
          `${run.workflow_name ?? 'Run'} (${run.tenant_name})`,
        )
      }
    >
      Cancel
    </Button>
  );
}

function RunsTab({ act }: { act: Act }) {
  const [page, setPage] = useState(1);
  const [status, setStatus] = useState('');
  return (
    <ListCard
      title="Runs"
      description="Active runs across all companies. Refreshes every 10 seconds."
      query={useOpsRuns(page, status)}
      columns={['Company', 'Workflow', 'Status', 'Trigger', 'Created']}
      empty="No runs"
      onPage={setPage}
      actions={
        <div className="w-44">
          <Select
            label="Status"
            value={status}
            onChange={(event) => {
              setStatus(event.target.value);
              setPage(1);
            }}
          >
            <option value="">All active</option>
            {RUN_STATUSES.map((s) => (
              <option key={s} value={s}>
                {humanize(s)}
              </option>
            ))}
          </Select>
        </div>
      }
      row={(run) => (
        <TableRow key={run.run_id}>
          <CompanyCell id={run.tenant_id} name={run.tenant_name} />
          <TableCell>{run.workflow_name ?? '-'}</TableCell>
          <TableCell>
            <StatusBadge value={run.status} />
          </TableCell>
          <TableCell className="text-[var(--text-muted)]">{humanize(run.trigger_source)}</TableCell>
          <TableCell className="whitespace-nowrap text-[var(--text-muted)]">{formatDateTime(run.created_at)}</TableCell>
          <TableCell className="text-right">
            <RunAction run={run} act={act} />
          </TableCell>
        </TableRow>
      )}
    />
  );
}

function WorkflowsTab({ act }: { act: Act }) {
  const [page, setPage] = useState(1);
  return (
    <ListCard
      title="Workflows"
      description="Platform-paused workflows are listed first."
      query={useOpsWorkflows(page)}
      columns={['Company', 'Workflow', 'State', 'Paused by platform']}
      empty="No workflows"
      onPage={setPage}
      row={(wf) => {
        const verb = wf.platform_paused_at ? 'resume' : 'pause';
        return (
          <TableRow key={wf.workflow_id}>
            <CompanyCell id={wf.tenant_id} name={wf.tenant_name} />
            <TableCell>{wf.workflow_name}</TableCell>
            <TableCell>
              <StatusBadge value={wf.state} />
            </TableCell>
            <TableCell className="whitespace-nowrap text-[var(--text-muted)]">
              {wf.platform_paused_at ? (
                <Badge variant="warning" size="xs">
                  {formatDateTime(wf.platform_paused_at)}
                </Badge>
              ) : (
                '-'
              )}
            </TableCell>
            <TableCell className="text-right">
              {(wf.platform_paused_at || wf.state === 'active') && (
                <Button
                  variant={verb === 'pause' ? 'danger' : 'primary'}
                  size="sm"
                  onClick={() =>
                    act(
                      { kind: 'workflows', id: wf.workflow_id, action: verb },
                      `${wf.workflow_name} (${wf.tenant_name})`,
                    )
                  }
                >
                  {humanize(verb)}
                </Button>
              )}
            </TableCell>
          </TableRow>
        );
      }}
    />
  );
}

function ConnectionsTab({ act }: { act: Act }) {
  const [page, setPage] = useState(1);
  return (
    <ListCard
      title="Connections"
      description="Only healthy connections can be polled, at most once a minute each."
      query={useOpsConnections(page)}
      columns={['Company', 'Provider', 'Status', 'Last health check']}
      empty="No connections"
      onPage={setPage}
      row={(conn) => (
        <TableRow key={conn.connection_id}>
          <CompanyCell id={conn.tenant_id} name={conn.tenant_name} />
          <TableCell>{humanize(conn.provider)}</TableCell>
          <TableCell>
            <StatusBadge value={conn.status} />
          </TableCell>
          <TableCell className="whitespace-nowrap text-[var(--text-muted)]">
            {formatDateTime(conn.last_health_check_at)}
          </TableCell>
          <TableCell className="text-right">
            <Button
              variant="outline"
              size="sm"
              disabled={conn.status !== 'healthy'}
              onClick={() =>
                act(
                  { kind: 'connections', id: conn.connection_id, action: 'poll' },
                  `${humanize(conn.provider)} (${conn.tenant_name})`,
                )
              }
            >
              Poll now
            </Button>
          </TableCell>
        </TableRow>
      )}
    />
  );
}

function AiTab({ act }: { act: Act }) {
  const query = useAiControl();
  return (
    <SectionCard
      title="AI provider"
      description="Platform-wide switch for AI steps. Document embeddings always use Gemini and are not affected."
    >
      <QueryState query={query}>
        {(ai) => (
          <div className="space-y-3">
            <p className="text-xs text-[var(--text-muted)]">
              Server default: {humanize(ai.default_primary)}, then {humanize(ai.default_fallback)}. "Only" and "off"
              override the provider chosen in a workflow step; with "off", AI steps fail their run.
            </p>
            {ai.mode !== 'default' && (
              <p className="text-xs text-[var(--text-muted)]">
                Changed {formatDateTime(ai.updated_at)}
                {ai.reason ? `: ${ai.reason}` : ''}
              </p>
            )}
            <ul className="divide-y divide-[var(--border)]">
              {(Object.keys(AI_MODE_LABELS) as AiMode[]).map((mode) => {
                const missingKey =
                  (mode === 'groq_only' && !ai.groq_configured) || (mode === 'gemini_only' && !ai.gemini_configured);
                return (
                  <li key={mode} className="flex items-center justify-between gap-3 py-2 text-sm">
                    <span>
                      {AI_MODE_LABELS[mode]}
                      {missingKey && <span className="text-xs text-[var(--text-muted)]"> (no API key)</span>}
                    </span>
                    {ai.mode === mode ? (
                      <Badge variant={mode === 'default' ? 'success' : 'warning'} size="xs">
                        Active
                      </Badge>
                    ) : (
                      <Button
                        variant={mode === 'all_off' ? 'danger' : 'outline'}
                        size="sm"
                        disabled={missingKey}
                        aria-label={`Use ${AI_MODE_LABELS[mode]}`}
                        onClick={() => act({ kind: 'ai-control', id: mode, action: 'set' }, AI_MODE_LABELS[mode])}
                      >
                        {mode === 'all_off' ? 'Turn off' : 'Use'}
                      </Button>
                    )}
                  </li>
                );
              })}
            </ul>
          </div>
        )}
      </QueryState>
    </SectionCard>
  );
}

function StorageTab({ act }: { act: Act }) {
  const [page, setPage] = useState(1);
  const [status, setStatus] = useState('');
  return (
    <ListCard
      title="Storage cleanup"
      description="Files of permanently deleted companies still waiting to be removed. File names are never shown."
      query={useStorageJobs(page, status)}
      columns={['Deleted company ID', 'Status', 'Attempts', 'Last error', 'Next attempt']}
      empty="No files waiting"
      onPage={setPage}
      actions={
        <div className="w-44">
          <Select
            label="Status"
            value={status}
            onChange={(event) => {
              setStatus(event.target.value);
              setPage(1);
            }}
          >
            <option value="">All</option>
            <option value="pending">Pending</option>
            <option value="dead">Gave up</option>
          </Select>
        </div>
      }
      row={(job) => (
        <TableRow key={job.id}>
          <TableCell className="font-mono text-xs">{job.former_tenant_id}</TableCell>
          <TableCell>
            <Badge variant={job.status === 'dead' ? 'danger' : 'warning'} size="xs">
              {job.status === 'dead' ? 'Gave up' : 'Pending'}
            </Badge>
          </TableCell>
          <TableCell className="tabular-nums">{job.attempts}</TableCell>
          <TableCell className="text-[var(--text-muted)]">{job.last_error ? humanize(job.last_error) : '-'}</TableCell>
          <TableCell className="whitespace-nowrap text-[var(--text-muted)]">
            {job.status === 'dead' ? '-' : formatDateTime(job.next_attempt_at)}
          </TableCell>
          <TableCell className="text-right">
            {job.status === 'dead' && (
              <Button
                variant="outline"
                size="sm"
                onClick={() =>
                  act(
                    { kind: 'storage-cleanup', id: job.id, action: 'retry' },
                    `File of deleted company ${job.former_tenant_id}`,
                  )
                }
              >
                Retry
              </Button>
            )}
          </TableCell>
        </TableRow>
      )}
    />
  );
}
