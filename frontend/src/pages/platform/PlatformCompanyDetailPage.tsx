import { ArrowLeft, Ban, RotateCcw, ShieldAlert, Trash2 } from 'lucide-react';
import { useState, type ReactNode } from 'react';
import { Link, useNavigate, useParams } from 'react-router-dom';
import {
  Pagination,
  PurgeDialog,
  QueryState,
  ReasonDialog,
  SectionCard,
  StatCard,
  StatusBadge,
} from '../../components/platform/shared';
import {
  Alert,
  Button,
  EmptyState,
  PageHeader,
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
import {
  useCompany,
  useCompanyDepartments,
  useCompanyLifecycle,
  useCompanyMembers,
  usePurgeCompany,
} from '../../lib/saHooks';
import {
  companyActionsFor,
  formatBytes,
  formatDate,
  formatDateTime,
  formatNumber,
  formatUsd,
  humanize,
  purgeErrorMessage,
} from '../../lib/saFormat';
import type { CompanyAction, CompanyDetail } from '../../lib/saTypes';

interface ActionCopy {
  title: string;
  description: string;
  confirm: string;
  done: string;
  variant: 'danger' | 'primary';
  reasonRequired: boolean;
}

const COMPANY_ACTION_COPY: Record<CompanyAction, ActionCopy> = {
  suspend: {
    title: 'Suspend company',
    description:
      'Members lose access to the workspace, scheduled and background runs stop, and published workflows are paused. No data is deleted.',
    confirm: 'Suspend',
    done: 'Company suspended',
    variant: 'danger',
    reasonRequired: true,
  },
  reactivate: {
    title: 'Reactivate company',
    description: 'Members can use the workspace again. Paused workflows stay paused until an owner resumes them.',
    confirm: 'Reactivate',
    done: 'Company reactivated',
    variant: 'primary',
    reasonRequired: false,
  },
  'soft-delete': {
    title: 'Soft-delete company',
    description:
      'Blocks all access and pauses workflows. The company can be restored until it is permanently deleted after the retention window.',
    confirm: 'Soft-delete',
    done: 'Company soft-deleted',
    variant: 'danger',
    reasonRequired: true,
  },
  restore: {
    title: 'Restore company',
    description: 'Returns the company to active. Paused workflows stay paused until an owner resumes them.',
    confirm: 'Restore',
    done: 'Company restored',
    variant: 'primary',
    reasonRequired: false,
  },
};

type DialogKind = CompanyAction | 'purge' | null;

function Facts({ rows }: { rows: [string, ReactNode][] }) {
  return (
    <dl className="grid gap-x-6 gap-y-3 sm:grid-cols-2">
      {rows.map(([label, value]) => (
        <div key={label}>
          <dt className="text-xs text-[var(--text-muted)]">{label}</dt>
          <dd className="mt-0.5 text-sm text-[var(--text)]">{value}</dd>
        </div>
      ))}
    </dl>
  );
}

function MembersTab({ id }: { id: string }) {
  const [page, setPage] = useState(1);
  const members = useCompanyMembers(id, page);
  return (
    <QueryState query={members}>
      {(data) =>
        data.items.length === 0 ? (
          <EmptyState title="No members" description="This company has no members." />
        ) : (
          <div>
            <Table aria-label="Members">
              <TableHeader>
                <TableRow>
                  <TableHead>User</TableHead>
                  <TableHead>Role</TableHead>
                  <TableHead>Account</TableHead>
                  <TableHead>Joined</TableHead>
                </TableRow>
              </TableHeader>
              <TableBody>
                {data.items.map((m) => (
                  <TableRow key={m.user_id}>
                    <TableCell>
                      <Link
                        to={`/platform/users/${m.user_id}`}
                        className="font-medium hover:text-[var(--primary)] hover:underline"
                      >
                        {m.email}
                      </Link>
                      {m.full_name && <div className="text-xs text-[var(--text-subtle)]">{m.full_name}</div>}
                    </TableCell>
                    <TableCell>{humanize(m.role)}</TableCell>
                    <TableCell>
                      <StatusBadge value={m.is_active ? 'active' : 'disabled'} />
                    </TableCell>
                    <TableCell className="whitespace-nowrap text-[var(--text-muted)]">{formatDate(m.joined_at)}</TableCell>
                  </TableRow>
                ))}
              </TableBody>
            </Table>
            <Pagination page={data.page} pageSize={data.page_size} total={data.total} onPage={setPage} />
          </div>
        )
      }
    </QueryState>
  );
}

function DepartmentsTab({ id }: { id: string }) {
  const [page, setPage] = useState(1);
  const departments = useCompanyDepartments(id, page);
  return (
    <QueryState query={departments}>
      {(data) =>
        data.items.length === 0 ? (
          <EmptyState title="No departments" description="This company has no departments." />
        ) : (
          <div>
            <Table aria-label="Departments">
              <TableHeader>
                <TableRow>
                  <TableHead>Department</TableHead>
                  <TableHead>Type</TableHead>
                  <TableHead>Status</TableHead>
                  <TableHead className="text-right">Members</TableHead>
                  <TableHead className="text-right">Workflows</TableHead>
                </TableRow>
              </TableHeader>
              <TableBody>
                {data.items.map((d) => (
                  <TableRow key={d.id}>
                    <TableCell>
                      <div className="font-medium">{d.name}</div>
                      <div className="font-mono text-xs text-[var(--text-subtle)]">{d.code}</div>
                    </TableCell>
                    <TableCell>{humanize(d.department_type)}</TableCell>
                    <TableCell>
                      <StatusBadge value={d.status} />
                    </TableCell>
                    <TableCell className="text-right tabular-nums">{formatNumber(d.member_count)}</TableCell>
                    <TableCell className="text-right tabular-nums">{formatNumber(d.workflow_count)}</TableCell>
                  </TableRow>
                ))}
              </TableBody>
            </Table>
            <Pagination page={data.page} pageSize={data.page_size} total={data.total} onPage={setPage} />
          </div>
        )
      }
    </QueryState>
  );
}

function CompanyBody({ company }: { company: CompanyDetail }) {
  const navigate = useNavigate();
  const { toast } = useToast();
  const lifecycle = useCompanyLifecycle(company.id);
  const purge = usePurgeCompany(company.id);
  const [dialog, setDialog] = useState<DialogKind>(null);
  const allowed = companyActionsFor(company.status);
  const s = company.stats;

  function open(kind: Exclude<DialogKind, null>) {
    lifecycle.reset();
    purge.reset();
    setDialog(kind);
  }

  function runLifecycle(action: CompanyAction, reason: string | undefined) {
    lifecycle.mutate(
      { action, reason },
      {
        onSuccess: (result) => {
          setDialog(null);
          const paused = result.paused_workflow_versions;
          toast({
            title: COMPANY_ACTION_COPY[action].done,
            description: paused > 0 ? `${paused} workflow version(s) paused.` : undefined,
            variant: 'success',
          });
        },
      },
    );
  }

  const copy = dialog && dialog !== 'purge' ? COMPANY_ACTION_COPY[dialog] : null;

  return (
    <div className="space-y-6">
      <PageHeader
        title={company.name}
        description={`${company.slug} - ${humanize(company.plan)} plan - ${company.region.toUpperCase()}`}
        badge={<StatusBadge value={company.status} />}
        actions={
          <>
            {allowed.suspend && (
              <Button variant="outline" size="sm" onClick={() => open('suspend')}>
                <Ban className="h-3.5 w-3.5" />
                Suspend
              </Button>
            )}
            {allowed.reactivate && (
              <Button variant="primary" size="sm" onClick={() => open('reactivate')}>
                <RotateCcw className="h-3.5 w-3.5" />
                Reactivate
              </Button>
            )}
            {allowed.restore && (
              <Button variant="primary" size="sm" onClick={() => open('restore')}>
                <RotateCcw className="h-3.5 w-3.5" />
                Restore
              </Button>
            )}
            {allowed.softDelete && (
              <Button variant="danger" size="sm" onClick={() => open('soft-delete')}>
                <Trash2 className="h-3.5 w-3.5" />
                Soft-delete
              </Button>
            )}
            {allowed.permanentDelete && (
              <Button variant="danger" size="sm" onClick={() => open('purge')}>
                <ShieldAlert className="h-3.5 w-3.5" />
                Delete permanently
              </Button>
            )}
          </>
        }
      />

      {company.status === 'suspended' && (
        <Alert kind="warning">
          Suspended {formatDateTime(company.suspended_at)}
          {company.suspended_reason ? `: ${company.suspended_reason}` : '.'}
        </Alert>
      )}
      {company.status === 'soft_deleted' && (
        <Alert kind="error">
          Soft-deleted {formatDateTime(company.deleted_at)}
          {company.deleted_reason ? `: ${company.deleted_reason}` : '.'} Permanent deletion becomes possible after{' '}
          {formatDateTime(company.purge_eligible_at)}.
        </Alert>
      )}

      <section aria-label="Statistics" className="grid grid-cols-2 gap-4 lg:grid-cols-4">
        <StatCard label="Members" value={formatNumber(s.members)} />
        <StatCard label="Departments" value={formatNumber(s.departments)} />
        <StatCard
          label="Workflows"
          value={formatNumber(s.workflows_total)}
          hint={`${formatNumber(s.workflows_published)} published, ${formatNumber(s.workflows_paused)} paused`}
        />
        <StatCard label="Connections" value={formatNumber(s.connections_total)} />
        <StatCard label="Runs succeeded (30d)" value={formatNumber(s.runs_30d_succeeded)} tone="success" />
        <StatCard
          label="Runs failed (30d)"
          value={formatNumber(s.runs_30d_failed)}
          tone={s.runs_30d_failed > 0 ? 'danger' : 'neutral'}
        />
        <StatCard
          label="AI this month"
          value={formatUsd(s.ai_cost_usd_month)}
          hint={`${formatNumber(s.ai_tokens_month)} tokens, cap ${formatUsd(company.monthly_ai_cost_cap_usd)}`}
        />
        <StatCard label="Stored files" value={formatBytes(s.storage_bytes)} />
      </section>

      <SectionCard title="Billing">
        {company.subscription ? (
          <Facts
            rows={[
              ['Plan', humanize(company.subscription.plan)],
              ['Subscription status', <StatusBadge key="st" value={company.subscription.status} />],
              ['Stripe subscription', company.subscription.has_stripe_subscription ? 'Linked' : 'None'],
              ['Current period ends', formatDate(company.subscription.current_period_end)],
              ['Cancels at period end', company.subscription.cancel_at_period_end ? 'Yes' : 'No'],
            ]}
          />
        ) : (
          <p className="text-sm text-[var(--text-muted)]">No subscription record. This company is on the free tier.</p>
        )}
      </SectionCard>

      <Tabs defaultValue="members" className="space-y-4">
        <TabsList>
          <TabsTrigger value="members">Members</TabsTrigger>
          <TabsTrigger value="departments">Departments</TabsTrigger>
        </TabsList>
        <TabsContent value="members">
          <MembersTab id={company.id} />
        </TabsContent>
        <TabsContent value="departments">
          <DepartmentsTab id={company.id} />
        </TabsContent>
      </Tabs>

      {copy && dialog && dialog !== 'purge' && (
        <ReasonDialog
          open
          onOpenChange={(next) => !next && setDialog(null)}
          title={copy.title}
          description={copy.description}
          confirmLabel={copy.confirm}
          variant={copy.variant}
          reasonRequired={copy.reasonRequired}
          loading={lifecycle.isPending}
          error={lifecycle.isError ? getErrorMessage(lifecycle.error) : null}
          onSubmit={(reason) => runLifecycle(dialog, reason)}
        />
      )}

      {dialog === 'purge' && (
        <PurgeDialog
          open
          onOpenChange={(next) => !next && setDialog(null)}
          slug={company.slug}
          purgeEligibleAt={company.purge_eligible_at}
          loading={purge.isPending}
          error={purge.isError ? purgeErrorMessage(purge.error) : null}
          onSubmit={(input) =>
            purge.mutate(input, {
              onSuccess: (result) => {
                toast({
                  title: 'Company permanently deleted',
                  description: `${formatNumber(result.rows_deleted.tenants ?? 0)} company erased, ${formatNumber(
                    result.storage_objects_deleted,
                  )} file(s) removed.`,
                  variant: 'success',
                });
                navigate('/platform/companies', { replace: true });
              },
            })
          }
        />
      )}
    </div>
  );
}

export default function PlatformCompanyDetailPage() {
  const { id } = useParams<{ id: string }>();
  const company = useCompany(id);

  return (
    <div className="space-y-4">
      <Link
        to="/platform/companies"
        className="inline-flex items-center gap-1.5 text-xs font-medium text-[var(--text-muted)] hover:text-[var(--text)]"
      >
        <ArrowLeft className="h-3.5 w-3.5" />
        Companies
      </Link>
      <QueryState query={company} rows={6}>
        {(data) => <CompanyBody company={data} />}
      </QueryState>
    </div>
  );
}
