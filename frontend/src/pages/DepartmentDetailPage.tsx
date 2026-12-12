import { useState, type FormEvent } from 'react';
import { useNavigate, useParams, useSearchParams } from 'react-router-dom';
import * as DropdownMenu from '@radix-ui/react-dropdown-menu';
import { useQueryClient } from '@tanstack/react-query';
import {
  Activity,
  Archive,
  ArrowLeft,
  BookOpen,
  CheckCircle2,
  Cpu,
  MoreHorizontal,
  Edit3,
  PauseCircle,
  Play,
  Plug,
  Plus,
  RefreshCw,
  Sparkles,
  Trash2,
  UserPlus,
  Users,
  Workflow,
} from 'lucide-react';
import {
  Alert,
  Avatar,
  Badge,
  Button,
  Card,
  ConfirmDialog,
  Dialog,
  EmptyState,
  ErrorState,
  Input,
  Meter,
  PageHeader,
  PanelEmpty,
  PanelHeader,
  RoleBadge,
  Select,
  Skeleton,
  StatCard,
  StatGrid,
  StatusDot,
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
  Textarea,
  Tooltip,
  useToast,
} from '../components/kit';
import { DeptApprovalsPanel } from '../components/DeptApprovalsPanel';
import { DeptTemplateGallery } from '../components/DeptTemplateGallery';
import { SocialVideosPanel } from '../components/SocialVideosPanel';
import { getErrorMessage } from '../lib/api';
import {
  useAuthorize,
  useDeleteConnection,
  useDirectConnect,
  usePoll,
  useRevoke,
} from '../lib/connectionsApi';
import {
  useAssignDepartmentMembers,
  useChangeDepartmentStatus,
  useDepartmentDashboard,
  useRemoveDepartmentMember,
  useUpdateDepartment,
  useUpdateDepartmentMemberRole,
  type DepartmentType,
} from '../lib/departmentsApi';
import { useActiveTenant, useMe } from '../lib/hooks';
import { formatProvider } from '../lib/providers';
import { formatDuration, runTone, statusLabel, timeAgo } from '../lib/runStatus';
import { syncConnectionKnowledge } from '../lib/knowledgeApi';
import { useMembers } from '../lib/membersApi';
import type { DepartmentRole } from '../lib/types';
import {
  useCreateDeptWorkflow,
  useDeleteDeptWorkflow,
  useDeptApprovals,
  useGenerateWorkflowCopilot,
  useResumeDeptWorkflow,
} from '../lib/deptWorkflowsApi';

const DEPT_TYPE_CHOICES: { value: DepartmentType; label: string }[] = [
  { value: 'support', label: 'Customer Support' },
  { value: 'finance', label: 'Finance & Accounts' },
  { value: 'sales', label: 'Sales & CRM' },
  { value: 'legal', label: 'Legal & Compliance' },
  { value: 'operations', label: 'Internal Operations' },
  { value: 'marketing', label: 'Social Marketing' },
];

const TIMEZONE_CHOICES = [
  'Asia/Karachi',
  'UTC',
  'Asia/Dubai',
  'Asia/Singapore',
  'Asia/Tokyo',
  'Europe/London',
  'Europe/Berlin',
  'America/New_York',
  'America/Chicago',
  'America/Los_Angeles',
  'Australia/Sydney',
];

const KB_SYNCABLE_PROVIDERS = new Set(['hubspot', 'zoho_books', 'google_drive']);

interface DeptGovernanceSettings {
  require_human_review: boolean;
  mandatory_human_approval: boolean;
  financial_policy_strict: boolean;
  auto_triage_enabled: boolean;
}

const MENU_ITEM =
  'flex h-8 cursor-pointer items-center gap-2.5 rounded-[var(--radius-md)] px-2.5 text-[13px] text-[var(--text)] outline-none data-[highlighted]:bg-[var(--surface-muted)]';

const TAB_VALUES = ['overview', 'runs', 'members', 'connections', 'templates', 'videos', 'approvals'];

export default function DepartmentDetailPage() {
  const { id } = useParams<{ id: string }>();
  const departmentId = id ?? '';
  const navigate = useNavigate();
  const queryClient = useQueryClient();
  const { active } = useActiveTenant();
  const { data: me } = useMe();
  const { toast } = useToast();

  const isAdminOrOwner = active?.role === 'owner' || active?.role === 'admin';
  const currentUserId = me?.id;

  const { data: dashboard, isLoading, error, refetch } = useDepartmentDashboard(departmentId);
  const { data: companyMembers } = useMembers();
  const pendingApprovalsQuery = useDeptApprovals(departmentId, 'pending');

  const updateDept = useUpdateDepartment(departmentId);
  const statusMutation = useChangeDepartmentStatus();
  const assignMembers = useAssignDepartmentMembers(departmentId);
  const updateMemberRole = useUpdateDepartmentMemberRole(departmentId);
  const removeMember = useRemoveDepartmentMember(departmentId);

  const authorizeConn = useAuthorize();
  const directConnect = useDirectConnect();
  const pollConn = usePoll();
  const revokeConn = useRevoke();
  const deleteConn = useDeleteConnection();
  const createWorkflow = useCreateDeptWorkflow(departmentId);
  const deleteWorkflow = useDeleteDeptWorkflow(departmentId);
  const resumeWorkflow = useResumeDeptWorkflow(departmentId);
  const generateCopilot = useGenerateWorkflowCopilot(departmentId);

  const [deleteWfTarget, setDeleteWfTarget] = useState<{ id: string; name: string } | null>(null);
  const [confirmStatusAction, setConfirmStatusAction] = useState<'deactivate' | 'archive' | null>(
    null,
  );
  const [statusLoadingAction, setStatusLoadingAction] = useState<
    'activate' | 'deactivate' | 'archive' | null
  >(null);

  const [searchParams, setSearchParams] = useSearchParams();
  const requestedTab = searchParams.get('tab') ?? 'overview';
  const setActiveTab = (tab: string) => {
    setSearchParams(tab === 'overview' ? {} : { tab }, { replace: true });
  };
  const [assignModalOpen, setAssignModalOpen] = useState(false);
  const [selectedUserIds, setSelectedUserIds] = useState<string[]>([]);
  const [assignRole, setAssignRole] = useState<DepartmentRole | ''>('');
  const [memberActionError, setMemberActionError] = useState<string | null>(null);

  const [connectModalOpen, setConnectModalOpen] = useState(false);
  const [connProvider, setConnProvider] = useState('gmail');
  const [connAccount, setConnAccount] = useState('');
  const [connToken, setConnToken] = useState('');
  const [disconnectTarget, setDisconnectTarget] = useState<{
    id: string;
    label: string;
  } | null>(null);
  const [deleteConnTarget, setDeleteConnTarget] = useState<{
    id: string;
    label: string;
  } | null>(null);
  const [pollingConnId, setPollingConnId] = useState<string | null>(null);
  const [syncingConnId, setSyncingConnId] = useState<string | null>(null);

  const [wfModalOpen, setWfModalOpen] = useState(false);
  const [wfName, setWfName] = useState('');
  const [wfDesc, setWfDesc] = useState('');
  const [wfCreateError, setWfCreateError] = useState<string | null>(null);
  const [copilotOpen, setCopilotOpen] = useState(false);
  const [copilotPrompt, setCopilotPrompt] = useState('');
  const [copilotError, setCopilotError] = useState<string | null>(null);

  const [editModalOpen, setEditModalOpen] = useState(false);
  const [editName, setEditName] = useState('');
  const [editDesc, setEditDesc] = useState('');
  const [editCap, setEditCap] = useState('');
  const [editDeptType, setEditDeptType] = useState<DepartmentType>('operations');
  const [editTimezone, setEditTimezone] = useState('Asia/Karachi');
  const [editSettings, setEditSettings] = useState<DeptGovernanceSettings>({
    require_human_review: false,
    mandatory_human_approval: false,
    financial_policy_strict: false,
    auto_triage_enabled: false,
  });
  const [editError, setEditError] = useState<string | null>(null);

  if (isLoading) {
    return (
      <div className="space-y-6" aria-label="Loading department">
        <Skeleton className="h-12 w-72" />
        <div className="grid grid-cols-1 gap-4 sm:grid-cols-2 lg:grid-cols-4">
          {[1, 2, 3, 4].map((i) => (
            <Skeleton key={i} className="h-28 w-full" />
          ))}
        </div>
        <Skeleton className="h-64 w-full" />
      </div>
    );
  }

  if (error || !dashboard) {
    return (
      <div className="mx-auto max-w-xl py-12 space-y-4">
        <ErrorState
          title="Could not load department"
          message={getErrorMessage(error) || 'Department dashboard unavailable.'}
          onRetry={() => void refetch()}
        />
        <div className="text-center">
          <Button variant="secondary" size="sm" onClick={() => navigate('/departments')}>
            <ArrowLeft className="h-4 w-4" />
            Back to departments
          </Button>
        </div>
      </div>
    );
  }

  const { department: dept, members, connections, workflows, recent_runs, metrics } = dashboard;
  const isDeptAdmin = isAdminOrOwner || dept.my_effective_role === 'admin';
  const canWriteWorkflows = isDeptAdmin || dept.my_effective_role === 'builder';
  const myRole = dept.my_effective_role ?? active?.role;
  const pendingApprovalsCount = pendingApprovalsQuery.data?.length ?? 0;

  const assignedSet = new Set(members.map((m) => m.user_id));
  const unassignedCompanyMembers = (companyMembers ?? []).filter(
    (m) => !assignedSet.has(m.user_id),
  );
  const pausedWorkflows = workflows.filter((w) => w.latest_version_status === 'paused');

  const openEditModal = () => {
    setEditError(null);
    setEditName(dept.name);
    setEditDesc(dept.description ?? '');
    setEditCap(dept.monthly_ai_cost_cap_usd != null ? String(dept.monthly_ai_cost_cap_usd) : '');
    setEditDeptType((dept.department_type as DepartmentType | undefined) ?? 'operations');
    setEditTimezone(dept.timezone || 'Asia/Karachi');
    const rawSettings = dept.settings ?? {};
    setEditSettings({
      require_human_review: Boolean(rawSettings.require_human_review),
      mandatory_human_approval: Boolean(rawSettings.mandatory_human_approval),
      financial_policy_strict: Boolean(rawSettings.financial_policy_strict),
      auto_triage_enabled: Boolean(rawSettings.auto_triage_enabled),
    });
    setEditModalOpen(true);
  };

  const handleSaveEdit = async (e: FormEvent) => {
    e.preventDefault();
    setEditError(null);
    const capVal = editCap.trim() ? Number(editCap) : null;
    try {
      await updateDept.mutateAsync({
        name: editName.trim() || dept.name,
        description: editDesc.trim(),
        department_type: editDeptType,
        timezone: editTimezone.trim() || 'Asia/Karachi',
        settings: {
          ...(dept.settings ?? {}),
          ...editSettings,
        },
        monthly_ai_cost_cap_usd: capVal,
        clear_cost_cap: !editCap.trim(),
      });
      setEditModalOpen(false);
      toast({ title: 'Department updated', variant: 'success' });
    } catch (err) {
      setEditError(getErrorMessage(err));
    }
  };

  const handleStatusAction = async (action: 'activate' | 'deactivate' | 'archive') => {
    setStatusLoadingAction(action);
    try {
      if (statusMutation.mutateAsync) {
        await statusMutation.mutateAsync({ departmentId, action });
      } else {
        await new Promise<void>((resolve, reject) => {
          statusMutation.mutate(
            { departmentId, action },
            {
              onSuccess: () => resolve(),
              onError: (err) => reject(err),
            },
          );
        });
      }
      toast({
        title:
          action === 'activate'
            ? 'Department activated'
            : action === 'deactivate'
              ? 'Department deactivated'
              : 'Department archived',
        variant: 'success',
      });
      setConfirmStatusAction(null);
      void refetch();
    } catch (err) {
      toast({
        title: `Could not ${action} department`,
        description: getErrorMessage(err),
        variant: 'danger',
      });
    } finally {
      setStatusLoadingAction(null);
    }
  };

  const handleAssignSubmit = async (e: FormEvent) => {
    e.preventDefault();
    if (selectedUserIds.length === 0) return;
    setMemberActionError(null);
    try {
      await assignMembers.mutateAsync({
        user_ids: selectedUserIds,
        role: assignRole || null,
      });
      setSelectedUserIds([]);
      setAssignRole('');
      setAssignModalOpen(false);
      toast({ title: 'Members assigned', variant: 'success' });
    } catch (err) {
      setMemberActionError(getErrorMessage(err));
    }
  };

  const handleDirectConnect = async (e: FormEvent) => {
    e.preventDefault();
    if (!connAccount.trim() || !connToken.trim()) return;
    try {
      await directConnect.mutateAsync({
        provider: connProvider,
        external_account_id: connAccount.trim(),
        credentials: { access_token: connToken.trim() },
        department_id: departmentId,
      });
      setConnAccount('');
      setConnToken('');
      setConnectModalOpen(false);
      toast({ title: 'Connection added', variant: 'success' });
      void refetch();
    } catch {
    }
  };

  const handleOAuthConnect = (provider: string) => {
    authorizeConn.mutate(
      { provider, department_id: departmentId },
      {
        onSuccess: ({ authorize_url }) => {
          window.location.assign(authorize_url);
        },
      },
    );
  };

  const handleCreateDeptWorkflow = async (e: FormEvent) => {
    e.preventDefault();
    if (!wfName.trim()) return;
    setWfCreateError(null);
    try {
      const created = await createWorkflow.mutateAsync({
        name: wfName.trim(),
        description: wfDesc.trim() || undefined,
      });
      setWfName('');
      setWfDesc('');
      setWfModalOpen(false);
      navigate(`/departments/${departmentId}/workflows/${created.id}`);
    } catch (err) {
      setWfCreateError(getErrorMessage(err));
    }
  };

  const handleResumeWorkflow = async (workflowId: string, workflowName: string) => {
    try {
      await resumeWorkflow.mutateAsync(workflowId);
      toast({
        title: `Resumed "${workflowName}"`,
        description: 'Workflow is active again.',
        variant: 'success',
      });
      void refetch();
    } catch (err) {
      toast({
        title: 'Could not resume workflow',
        description: getErrorMessage(err),
        variant: 'danger',
      });
    }
  };

  const handlePollConnection = async (connId: string) => {
    setPollingConnId(connId);
    try {
      const res = await pollConn.mutateAsync(connId);
      toast({
        title: 'Poll complete',
        description:
          res?.inserted && res.inserted > 0
            ? `Ingested ${res.inserted} new event(s).`
            : 'No new events found.',
        variant: 'success',
      });
      void refetch();
    } catch (err) {
      toast({
        title: 'Poll failed',
        description: getErrorMessage(err),
        variant: 'danger',
      });
    } finally {
      setPollingConnId(null);
    }
  };

  const handleSyncToKb = async (connId: string, providerName: string) => {
    setSyncingConnId(connId);
    try {
      const res = await syncConnectionKnowledge(connId);
      void queryClient.invalidateQueries({ queryKey: ['knowledge'] });
      toast({
        title: 'Synced to Knowledge Base',
        description: `Indexed ${res.synced_count} record(s) from ${formatProvider(providerName)}.`,
        variant: 'success',
      });
    } catch (err) {
      toast({
        title: 'Knowledge sync failed',
        description: getErrorMessage(err),
        variant: 'danger',
      });
    } finally {
      setSyncingConnId(null);
    }
  };

  const handleConfirmDisconnect = async () => {
    if (!disconnectTarget) return;
    try {
      const res = await revokeConn.mutateAsync(disconnectTarget.id);
      const count = res?.paused_workflows?.length ?? 0;
      toast({
        title: 'Connection disconnected',
        description:
          count > 0
            ? `Paused ${count} workflow(s). Resume manually after reconnecting.`
            : undefined,
        variant: count > 0 ? 'warning' : 'success',
      });
      setDisconnectTarget(null);
      void refetch();
    } catch (err) {
      toast({
        title: 'Disconnect failed',
        description: getErrorMessage(err),
        variant: 'danger',
      });
    }
  };

  const handleConfirmDeleteConnection = async () => {
    if (!deleteConnTarget) return;
    try {
      const res = await deleteConn.mutateAsync(deleteConnTarget.id);
      const count = res?.paused_workflows?.length ?? 0;
      toast({
        title: 'Connection deleted',
        description:
          count > 0
            ? `Paused ${count} dependent workflow(s).`
            : `${deleteConnTarget.label} was permanently deleted.`,
        variant: count > 0 ? 'warning' : 'success',
      });
      setDeleteConnTarget(null);
      void refetch();
    } catch (err) {
      toast({
        title: 'Delete failed',
        description: getErrorMessage(err),
        variant: 'danger',
      });
    }
  };

  const statusVariant =
    dept.status === 'active' ? 'success' : dept.status === 'inactive' ? 'warning' : 'neutral';

  const isMarketing = dept.department_type === 'marketing';
  const canSeeApprovals = isDeptAdmin || myRole === 'reviewer' || isAdminOrOwner;
  const activeTab =
    TAB_VALUES.includes(requestedTab) &&
    (requestedTab !== 'approvals' || canSeeApprovals) &&
    (requestedTab !== 'videos' || isMarketing)
      ? requestedTab
      : 'overview';
  const aiSpend = Number(metrics.ai_cost_usd);

  const timezoneOptions = TIMEZONE_CHOICES.includes(editTimezone)
    ? TIMEZONE_CHOICES
    : [editTimezone, ...TIMEZONE_CHOICES];

  return (
    <div className="space-y-6">
      <div>
        <button
          type="button"
          onClick={() => navigate('/departments')}
          className="mb-3 inline-flex cursor-pointer items-center gap-1.5 rounded text-[13px] text-[var(--text-muted)] hover:text-[var(--text)] md:hidden"
        >
          <ArrowLeft className="h-3.5 w-3.5" />
          Departments
        </button>

        <PageHeader
          title={dept.name}
          description={dept.description || undefined}
          badge={
            <div className="flex flex-wrap items-center gap-1.5">
              <Badge variant={statusVariant} className="capitalize">
                {dept.status}
              </Badge>
              <span className="font-mono text-xs text-[var(--text-subtle)]">{dept.code}</span>
              {myRole && <RoleBadge role={myRole} />}
            </div>
          }
          actions={
            <>
              <Button
                variant="ghost"
                aria-label="Refresh"
                className="px-2.5"
                onClick={() => void refetch()}
              >
                <RefreshCw className="h-4 w-4" />
              </Button>
              {isAdminOrOwner && (
                <>
                  <Button variant="secondary" onClick={openEditModal}>
                    <Edit3 className="h-4 w-4" />
                    Edit
                  </Button>
                  <DropdownMenu.Root>
                    <DropdownMenu.Trigger asChild>
                      <Button
                        variant="secondary"
                        aria-label="More department actions"
                        className="px-2.5"
                        loading={Boolean(statusLoadingAction)}
                      >
                        <MoreHorizontal className="h-4 w-4" />
                      </Button>
                    </DropdownMenu.Trigger>
                    <DropdownMenu.Portal>
                      <DropdownMenu.Content
                        align="end"
                        sideOffset={6}
                        className="ws-pop z-50 w-48 rounded-[var(--radius-xl)] border border-[var(--border)] bg-[var(--surface-elevated)] p-1.5 shadow-[var(--shadow-md)]"
                      >
                        {dept.status === 'active' ? (
                          <DropdownMenu.Item
                            onSelect={() => setConfirmStatusAction('deactivate')}
                            className={MENU_ITEM}
                          >
                            <PauseCircle className="h-4 w-4 text-[var(--text-subtle)]" />
                            Deactivate
                          </DropdownMenu.Item>
                        ) : (
                          <DropdownMenu.Item
                            onSelect={() => void handleStatusAction('activate')}
                            className={MENU_ITEM}
                          >
                            <CheckCircle2 className="h-4 w-4 text-[var(--text-subtle)]" />
                            Activate
                          </DropdownMenu.Item>
                        )}
                        {dept.status !== 'archived' && (
                          <DropdownMenu.Item
                            onSelect={() => setConfirmStatusAction('archive')}
                            className={`${MENU_ITEM} !text-[var(--danger)]`}
                          >
                            <Archive className="h-4 w-4" />
                            Archive
                          </DropdownMenu.Item>
                        )}
                      </DropdownMenu.Content>
                    </DropdownMenu.Portal>
                  </DropdownMenu.Root>
                </>
              )}
            </>
          }
        />
      </div>

      {pausedWorkflows.length > 0 && (
        <Alert kind="warning">
          <div className="flex flex-col gap-2 sm:flex-row sm:items-center sm:justify-between">
            <div>
              <p className="font-semibold text-[var(--text)]">
                {pausedWorkflows.length} workflow{pausedWorkflows.length > 1 ? 's' : ''} paused
              </p>
              <ul className="mt-1 space-y-1">
                {pausedWorkflows.map((wf) => (
                  <li key={wf.id} className="flex flex-wrap items-center gap-2 text-[var(--text-muted)]">
                    <span className="font-medium text-[var(--text)]">{wf.name}</span>
                    {wf.pause_reason && <span>{wf.pause_reason}</span>}
                    {isDeptAdmin && (
                      <Button
                        size="sm"
                        variant="secondary"
                        loading={resumeWorkflow.isPending && resumeWorkflow.variables === wf.id}
                        onClick={() => void handleResumeWorkflow(wf.id, wf.name)}
                        className="h-7 px-2 text-xs"
                      >
                        <Play className="h-3 w-3" />
                        Resume
                      </Button>
                    )}
                  </li>
                ))}
              </ul>
            </div>
          </div>
        </Alert>
      )}

      <StatGrid>
        <StatCard
          title="Members"
          value={metrics.total_members}
          subtitle={`Assigned to ${dept.code}`}
          icon={Users}
        />
        <StatCard
          title="Connections"
          value={`${metrics.healthy_connections}/${metrics.total_connections}`}
          subtitle="Healthy / total"
          icon={Plug}
        />
        <StatCard
          title="Workflows"
          value={metrics.total_workflows}
          subtitle={`${metrics.published_workflows} active, ${metrics.paused_workflows} paused`}
          icon={Workflow}
        />
        <StatCard
          title="AI spend this month"
          value={`$${Number(metrics.ai_cost_usd).toFixed(4)}`}
          subtitle={`${metrics.ai_total_tokens.toLocaleString()} tokens`}
          icon={Cpu}
        />
      </StatGrid>

      <Tabs value={activeTab} onValueChange={setActiveTab}>
        <TabsList>
          <TabsTrigger value="overview">Overview</TabsTrigger>
          <TabsTrigger value="runs">Runs ({metrics.total_runs})</TabsTrigger>
          <TabsTrigger value="members">Members ({members.length})</TabsTrigger>
          <TabsTrigger value="connections">Connections ({connections.length})</TabsTrigger>
          <TabsTrigger value="templates">Templates</TabsTrigger>
          {isMarketing && <TabsTrigger value="videos">Videos</TabsTrigger>}
          {canSeeApprovals && (
            <TabsTrigger value="approvals">
              <span className="inline-flex items-center gap-1.5">
                Approvals
                {pendingApprovalsCount > 0 && (
                  <Badge variant="warning" size="xs">
                    {pendingApprovalsCount}
                  </Badge>
                )}
              </span>
            </TabsTrigger>
          )}
        </TabsList>

        <TabsContent value="overview">
          <div className="grid grid-cols-1 items-start gap-6 lg:grid-cols-3">
            <Card className="min-w-0 overflow-hidden lg:col-span-2">
              <PanelHeader
                title="Workflows"
                count={workflows.length}
                action={
                  canWriteWorkflows ? (
                    <div className="flex flex-wrap items-center gap-2">
                      <Button
                        size="sm"
                        variant="secondary"
                        onClick={() => {
                          setCopilotError(null);
                          setCopilotOpen(true);
                        }}
                      >
                        <Sparkles className="h-3.5 w-3.5 text-[var(--primary)]" />
                        AI Copilot
                      </Button>
                      <Button
                        size="sm"
                        onClick={() => {
                          setWfCreateError(null);
                          setWfModalOpen(true);
                        }}
                      >
                        <Plus className="h-4 w-4" />
                        New workflow
                      </Button>
                    </div>
                  ) : undefined
                }
              />
              {workflows.length === 0 ? (
                <PanelEmpty
                  icon={Workflow}
                  title="No workflows in this department"
                  action={
                    canWriteWorkflows ? (
                      <div className="flex flex-wrap items-center justify-center gap-2">
                        <Button
                          size="sm"
                          onClick={() => {
                            setCopilotError(null);
                            setCopilotOpen(true);
                          }}
                        >
                          <Sparkles className="h-3.5 w-3.5" />
                          Generate with AI Copilot
                        </Button>
                        <Button size="sm" variant="secondary" onClick={() => setActiveTab('templates')}>
                          Browse templates
                        </Button>
                      </div>
                    ) : undefined
                  }
                >
                  Build one from scratch or start from a template.
                </PanelEmpty>
              ) : (
                <ul className="divide-y divide-[var(--border)]">
                  {workflows.map((wf) => (
                    <li
                      key={wf.id}
                      className="flex flex-col gap-3 px-4 py-3.5 transition-colors hover:bg-[var(--surface-muted)]/50 sm:flex-row sm:items-center sm:justify-between sm:px-5"
                    >
                      <div className="min-w-0">
                        <div className="flex flex-wrap items-center gap-2">
                          <span className="text-sm font-medium text-[var(--text)]">{wf.name}</span>
                          <Badge
                            variant={
                              wf.latest_version_status === 'published'
                                ? 'success'
                                : wf.latest_version_status === 'paused'
                                  ? 'warning'
                                  : 'neutral'
                            }
                          >
                            {statusLabel(wf.latest_version_status)}
                          </Badge>
                          <span className="text-xs tabular-nums text-[var(--text-subtle)]">
                            v{wf.latest_version_number}
                          </span>
                        </div>
                        <p className="mt-0.5 text-[13px] text-[var(--text-muted)]">
                          {wf.description || 'No description'}
                        </p>
                        {wf.latest_version_status === 'paused' && wf.pause_reason && (
                          <p className="mt-0.5 text-[13px] text-[var(--warning)]">
                            Paused: {wf.pause_reason}
                          </p>
                        )}
                      </div>

                      <div className="flex shrink-0 items-center gap-1.5">
                        {wf.latest_version_status === 'paused' && isDeptAdmin && (
                          <Button
                            size="sm"
                            variant="secondary"
                            loading={resumeWorkflow.isPending && resumeWorkflow.variables === wf.id}
                            onClick={() => void handleResumeWorkflow(wf.id, wf.name)}
                          >
                            <Play className="h-3.5 w-3.5" />
                            Resume
                          </Button>
                        )}
                        <Button
                          size="sm"
                          variant="secondary"
                          onClick={() => navigate(`/departments/${departmentId}/workflows/${wf.id}`)}
                        >
                          Open builder
                        </Button>
                        {isDeptAdmin && (
                          <Button
                            size="sm"
                            variant="ghost"
                            className="px-2 hover:text-[var(--danger)]"
                            aria-label={`Delete ${wf.name}`}
                            onClick={() => setDeleteWfTarget({ id: wf.id, name: wf.name })}
                          >
                            <Trash2 className="h-4 w-4" />
                          </Button>
                        )}
                      </div>
                    </li>
                  ))}
                </ul>
              )}
            </Card>

            <div className="min-w-0 space-y-6">
              <Card className="overflow-hidden">
                <PanelHeader
                  title="Recent runs"
                  action={
                    recent_runs.length > 0 ? (
                      <Button size="sm" variant="ghost" onClick={() => setActiveTab('runs')}>
                        View all
                      </Button>
                    ) : undefined
                  }
                />
                {recent_runs.length === 0 ? (
                  <PanelEmpty icon={Activity} title="No runs yet" />
                ) : (
                  <ul className="divide-y divide-[var(--border)]">
                    {recent_runs.slice(0, 5).map((r) => (
                      <li key={r.id} className="flex items-center gap-3 px-4 py-2.5 sm:px-5">
                        <StatusDot tone={runTone(r.status)} pulse={r.status === 'running'} />
                        <div className="min-w-0 flex-1">
                          <p className="truncate text-[13px] font-medium text-[var(--text)]">
                            {r.workflow_name || 'Department workflow'}
                          </p>
                          <p className="text-xs text-[var(--text-subtle)]">
                            {timeAgo(r.finished_at ?? r.started_at) || 'Not started'}
                          </p>
                        </div>
                        <span className="text-xs text-[var(--text-muted)]">{statusLabel(r.status)}</span>
                      </li>
                    ))}
                  </ul>
                )}
              </Card>

              <Card className="overflow-hidden">
                <PanelHeader title="AI usage this month" />
                <div className="space-y-4 px-4 py-4 sm:px-5">
                  <Meter
                    label="Department cap"
                    used={aiSpend}
                    limit={
                      metrics.department_monthly_cap_usd != null
                        ? Number(metrics.department_monthly_cap_usd)
                        : null
                    }
                    format={(v) => `$${v.toFixed(2)}`}
                    unlimitedLabel="Shared company cap"
                  />
                  <dl className="space-y-2 text-[13px]">
                    {[
                      ['Company cap', `$${Number(metrics.company_monthly_cap_usd).toFixed(2)}`],
                      ['AI requests', metrics.ai_requests_count.toLocaleString()],
                      ['Prompt tokens', metrics.ai_prompt_tokens.toLocaleString()],
                      ['Completion tokens', metrics.ai_completion_tokens.toLocaleString()],
                    ].map(([label, value]) => (
                      <div key={label} className="flex justify-between gap-3">
                        <dt className="text-[var(--text-muted)]">{label}</dt>
                        <dd className="tabular-nums text-[var(--text)]">{value}</dd>
                      </div>
                    ))}
                  </dl>
                  <p className="border-t border-[var(--border)] pt-3 text-xs leading-relaxed text-[var(--text-subtle)]">
                    Workflows here can only use connections assigned to {dept.code}.
                  </p>
                </div>
              </Card>
            </div>
          </div>
        </TabsContent>

        <TabsContent value="runs">
          {recent_runs.length === 0 ? (
            <EmptyState
              icon={Activity}
              title="No runs yet"
              description="Runs appear here once a workflow in this department is triggered."
            />
          ) : (
            <div className="space-y-4">
              <div className="flex flex-wrap gap-x-6 gap-y-1 text-[13px] text-[var(--text-muted)]">
                {[
                  ['Total', metrics.total_runs, 'neutral'],
                  ['Succeeded', metrics.succeeded_runs, 'success'],
                  ['Failed', metrics.failed_runs, 'danger'],
                  ['Waiting on review', metrics.waiting_review_runs, 'warning'],
                ].map(([label, value, tone]) => (
                  <span key={label} className="inline-flex items-center gap-2">
                    <StatusDot tone={tone as 'neutral' | 'success' | 'danger' | 'warning'} />
                    {label}
                    <span className="font-medium tabular-nums text-[var(--text)]">{value}</span>
                  </span>
                ))}
                {metrics.total_runs > recent_runs.length && (
                  <span className="text-[var(--text-subtle)]">Showing the latest {recent_runs.length}</span>
                )}
              </div>
              <Table>
                <TableHeader>
                  <TableRow>
                    <TableHead>Workflow</TableHead>
                    <TableHead>Status</TableHead>
                    <TableHead>Trigger</TableHead>
                    <TableHead>Started</TableHead>
                    <TableHead>Duration</TableHead>
                    <TableHead className="text-right">Tokens</TableHead>
                    <TableHead className="text-right">Cost</TableHead>
                  </TableRow>
                </TableHeader>
                <TableBody>
                  {recent_runs.map((r) => (
                    <TableRow key={r.id}>
                      <TableCell>
                        <p className="font-medium">{r.workflow_name || 'Department workflow'}</p>
                        {r.error ? (
                          <p className="max-w-sm truncate text-xs text-[var(--danger)]" title={r.error}>
                            {r.error}
                          </p>
                        ) : (
                          <p className="font-mono text-xs text-[var(--text-subtle)]">
                            {r.trace_id.slice(0, 10)}
                          </p>
                        )}
                      </TableCell>
                      <TableCell>
                        <Badge variant={runTone(r.status)}>{statusLabel(r.status)}</Badge>
                      </TableCell>
                      <TableCell className="whitespace-nowrap text-[var(--text-muted)]">
                        {statusLabel(r.trigger_source)}
                      </TableCell>
                      <TableCell className="whitespace-nowrap text-[var(--text-muted)]">
                        {r.started_at ? new Date(r.started_at).toLocaleString() : 'Not started'}
                      </TableCell>
                      <TableCell className="whitespace-nowrap tabular-nums text-[var(--text-muted)]">
                        {formatDuration(r.started_at, r.finished_at) ?? '–'}
                      </TableCell>
                      <TableCell className="text-right tabular-nums text-[var(--text-muted)]">
                        {r.total_tokens.toLocaleString()}
                      </TableCell>
                      <TableCell className="text-right tabular-nums text-[var(--text-muted)]">
                        ${Number(r.cost_usd).toFixed(4)}
                      </TableCell>
                    </TableRow>
                  ))}
                </TableBody>
              </Table>
            </div>
          )}
        </TabsContent>

        <TabsContent value="members">
          <Card className="overflow-hidden">
            <PanelHeader
              title="Members"
              count={members.length}
              description={`Department roles override company roles inside ${dept.name}.`}
              action={
                isAdminOrOwner ? (
                  <Button
                    size="sm"
                    onClick={() => {
                      setMemberActionError(null);
                      setAssignModalOpen(true);
                    }}
                  >
                    <UserPlus className="h-4 w-4" />
                    Assign members
                  </Button>
                ) : undefined
              }
            />

            {memberActionError && (
              <div className="px-4 pt-4 sm:px-5">
                <Alert kind="error">{memberActionError}</Alert>
              </div>
            )}

            {members.length === 0 ? (
              <PanelEmpty icon={Users} title="No members assigned">
                Assign company members to give them access to this department.
              </PanelEmpty>
            ) : (
              <div className="divide-y divide-[var(--border)]">
                {members.map((m) => {
                  const isTargetCompanyAdmin = m.role === 'owner' || m.role === 'admin';
                  const displayRole = isTargetCompanyAdmin ? m.role : m.effective_role;
                  const isOtherDeptAdmin =
                    !isAdminOrOwner &&
                    m.effective_role === 'admin' &&
                    m.user_id !== currentUserId;

                  return (
                    <div
                      key={m.user_id}
                      className="flex flex-col gap-3 px-4 py-3 sm:flex-row sm:items-center sm:justify-between sm:px-5"
                    >
                      <div className="flex min-w-0 items-center gap-3">
                        <Avatar name={m.full_name || m.email} />
                        <div className="min-w-0">
                          <div className="truncate text-sm font-medium text-[var(--text)]">
                            {m.full_name || m.email}
                          </div>
                          <div className="truncate text-xs text-[var(--text-muted)]">{m.email}</div>
                        </div>
                      </div>

                      <div className="flex items-center gap-2.5 flex-wrap">
                        {displayRole === 'reviewer' ? (
                          <Tooltip content="Reviewers approve, edit, or reject AI proposals in Department Approvals.">
                            <span>
                              <RoleBadge role={displayRole} />
                            </span>
                          </Tooltip>
                        ) : (
                          <RoleBadge role={displayRole} />
                        )}

                        {isTargetCompanyAdmin ? (
                          <Badge variant="neutral" size="xs">
                            Company {m.role}
                          </Badge>
                        ) : (
                          isDeptAdmin && (
                            <select
                              aria-label={`Department role for ${m.email}`}
                              value={m.effective_role}
                              disabled={updateMemberRole.isPending || isOtherDeptAdmin}
                              onChange={async (e) => {
                                setMemberActionError(null);
                                try {
                                  await updateMemberRole.mutateAsync({
                                    userId: m.user_id,
                                    role: e.target.value as DepartmentRole,
                                  });
                                  toast({ title: 'Department role updated', variant: 'success' });
                                } catch (err) {
                                  setMemberActionError(getErrorMessage(err));
                                }
                              }}
                              className="h-8 rounded-[var(--radius-md)] border border-[var(--border)] bg-[var(--surface)] px-2.5 text-[13px] text-[var(--text)] focus:border-[var(--primary)] focus:outline-none focus:ring-[3px] focus:ring-[var(--primary-glow)] disabled:opacity-50 disabled:cursor-not-allowed"
                            >
                              {isAdminOrOwner ? (
                                <option value="admin">Department admin</option>
                              ) : (
                                m.effective_role === 'admin' && (
                                  <option value="admin" hidden disabled>
                                    Department admin
                                  </option>
                                )
                              )}
                              <option value="builder">Builder</option>
                              <option value="reviewer">Reviewer</option>
                              <option value="viewer">Viewer</option>
                            </select>
                          )
                        )}

                        {isAdminOrOwner && (
                          <Button
                            variant="ghost"
                            size="sm"
                            aria-label={`Remove ${m.email} from department`}
                            onClick={async () => {
                              setMemberActionError(null);
                              try {
                                await removeMember.mutateAsync(m.user_id);
                                toast({
                                  title: 'Member removed from department',
                                  variant: 'success',
                                });
                              } catch (err) {
                                setMemberActionError(getErrorMessage(err));
                              }
                            }}
                            className="text-[var(--danger)] hover:bg-[var(--danger-soft)]"
                          >
                            <Trash2 className="h-4 w-4" />
                          </Button>
                        )}
                      </div>
                    </div>
                  );
                })}
              </div>
            )}
          </Card>
        </TabsContent>

        <TabsContent value="connections">
          <Card className="overflow-hidden">
            <PanelHeader
              title="Connections"
              count={connections.length}
              description={`Mailboxes and apps used only by ${dept.name}.`}
              action={
                isDeptAdmin ? (
                  <Button size="sm" onClick={() => setConnectModalOpen(true)}>
                    <Plus className="h-4 w-4" />
                    Connect department app
                  </Button>
                ) : undefined
              }
            />

            {connections.length === 0 ? (
              <PanelEmpty icon={Plug} title="No department connections">
                Connect a Gmail mailbox or Slack channel for {dept.name}.
              </PanelEmpty>
            ) : (
              <div className="divide-y divide-[var(--border)]">
                {connections.map((c) => {
                  const canSyncKb =
                    canWriteWorkflows && KB_SYNCABLE_PROVIDERS.has(c.provider.toLowerCase());
                  const isConnected =
                    c.status === 'CONNECTED' || c.status.toLowerCase() === 'healthy';

                  return (
                    <div
                      key={c.id}
                      className="flex flex-col gap-3 px-4 py-3 sm:flex-row sm:items-center sm:justify-between sm:px-5"
                    >
                      <div>
                        <div className="flex items-center gap-2 flex-wrap">
                          <span className="text-sm font-medium text-[var(--text)]">
                            {formatProvider(c.provider)}
                          </span>
                          <span className="text-[13px] text-[var(--text-muted)]">
                            {c.external_account_id}
                          </span>
                          <Badge variant={isConnected ? 'success' : 'warning'}>
                            {statusLabel(c.status)}
                          </Badge>
                        </div>
                        <p className="mt-0.5 text-xs text-[var(--text-subtle)]">
                          {c.last_synced_at ? `Synced ${timeAgo(c.last_synced_at)}` : 'Never synced'}
                        </p>
                        {c.last_error && (
                          <p className="mt-1 text-xs text-[var(--danger)]">{c.last_error}</p>
                        )}
                      </div>

                      {(canSyncKb || isDeptAdmin) && (
                        <div className="flex flex-wrap items-center gap-2">
                          {canSyncKb && (
                            <Button
                              size="sm"
                              variant="outline"
                              loading={syncingConnId === c.id}
                              onClick={() => void handleSyncToKb(c.id, c.provider)}
                            >
                              <BookOpen className="h-3.5 w-3.5" />
                              Sync to knowledge base
                            </Button>
                          )}
                          {isDeptAdmin && (
                            <>
                              <Button
                                size="sm"
                                variant="secondary"
                                loading={pollingConnId === c.id}
                                onClick={() => void handlePollConnection(c.id)}
                              >
                                Poll
                              </Button>
                              <Button
                                size="sm"
                                variant="ghost"
                                className="text-[var(--danger)] hover:bg-[var(--danger-soft)]"
                                onClick={() =>
                                  setDisconnectTarget({
                                    id: c.id,
                                    label: c.external_account_id || formatProvider(c.provider),
                                  })
                                }
                              >
                                Disconnect
                              </Button>
                              <Button
                                size="sm"
                                variant="ghost"
                                aria-label={`Delete ${c.external_account_id || c.provider}`}
                                onClick={() =>
                                  setDeleteConnTarget({
                                    id: c.id,
                                    label: c.external_account_id || formatProvider(c.provider),
                                  })
                                }
                              >
                                <Trash2 className="h-4 w-4 text-[var(--danger)]" />
                              </Button>
                            </>
                          )}
                        </div>
                      )}
                    </div>
                  );
                })}
              </div>
            )}
          </Card>
        </TabsContent>

        <TabsContent value="templates">
          <DeptTemplateGallery
            departmentId={departmentId}
            canUse={canWriteWorkflows}
            onUsed={(wf) => navigate(`/departments/${departmentId}/workflows/${wf.id}`)}
          />
        </TabsContent>

        {isMarketing && (
          <TabsContent value="videos">
            <SocialVideosPanel departmentId={departmentId} canWrite={canWriteWorkflows} />
          </TabsContent>
        )}

        {canSeeApprovals && (
          <TabsContent value="approvals">
            <DeptApprovalsPanel departmentId={departmentId} />
          </TabsContent>
        )}
      </Tabs>

      <Dialog
        open={assignModalOpen}
        onOpenChange={setAssignModalOpen}
        title={`Assign members to ${dept.name}`}
      >
        {unassignedCompanyMembers.length === 0 ? (
          <p className="py-4 text-xs text-[var(--text-muted)]">
            All accepted company members are already assigned to {dept.name}.
          </p>
        ) : (
          <form onSubmit={handleAssignSubmit} className="space-y-4">
            <div className="max-h-60 overflow-y-auto divide-y divide-[var(--border)] rounded-[var(--radius-lg)] border border-[var(--border)] p-2">
              {unassignedCompanyMembers.map((m) => {
                const checked = selectedUserIds.includes(m.user_id);
                return (
                  <label
                    key={m.user_id}
                    className="flex items-center justify-between rounded-[var(--radius-md)] px-2 py-2 text-[13px] hover:bg-[var(--surface-muted)] cursor-pointer"
                  >
                    <div className="flex items-center gap-2.5">
                      <input
                        type="checkbox"
                        checked={checked}
                        onChange={(e) => {
                          if (e.target.checked) {
                            setSelectedUserIds((prev) => [...prev, m.user_id]);
                          } else {
                            setSelectedUserIds((prev) => prev.filter((uid) => uid !== m.user_id));
                          }
                        }}
                      />
                      <div>
                        <div className="font-medium text-[var(--text)]">{m.full_name || m.email}</div>
                        <div className="text-[11px] text-[var(--text-muted)]">{m.email}</div>
                      </div>
                    </div>
                    <RoleBadge role={m.role} />
                  </label>
                );
              })}
            </div>

            <Select
              label="Department role (optional override)"
              value={assignRole}
              onChange={(e) => setAssignRole(e.target.value as DepartmentRole | '')}
            >
              <option value="">Use Company Role (Default)</option>
              <option value="admin">Department Admin</option>
              <option value="builder">Department Builder</option>
              <option value="reviewer">Department Reviewer</option>
              <option value="viewer">Department Viewer</option>
            </Select>

            {(memberActionError || assignMembers.isError) && (
              <Alert kind="error">
                {memberActionError || getErrorMessage(assignMembers.error)}
              </Alert>
            )}

            <div className="flex justify-end gap-2">
              <Button
                type="button"
                variant="ghost"
                onClick={() => setAssignModalOpen(false)}
              >
                Cancel
              </Button>
              <Button
                type="submit"
                size="sm"
                disabled={selectedUserIds.length === 0}
                loading={assignMembers.isPending}
              >
                Assign selected ({selectedUserIds.length})
              </Button>
            </div>
          </form>
        )}
      </Dialog>

      <Dialog
        open={connectModalOpen}
        onOpenChange={setConnectModalOpen}
        title={`Connect an app to ${dept.name}`}
      >
        <form onSubmit={handleDirectConnect} className="space-y-4">
          {directConnect.isError && (
            <Alert kind="error">{getErrorMessage(directConnect.error)}</Alert>
          )}
          {authorizeConn.isError && (
            <Alert kind="error">{getErrorMessage(authorizeConn.error)}</Alert>
          )}

          <Select
            label="Provider"
            value={connProvider}
            onChange={(e) => setConnProvider(e.target.value)}
          >
            <option value="gmail">Gmail (Department Mailbox)</option>
            <option value="google_drive">Google Drive</option>
            <option value="google_calendar">Google Calendar</option>
            <option value="google_sheets">Google Sheets</option>
            <option value="slack">Slack (Department Channel)</option>
            <option value="hubspot">HubSpot (CRM &amp; Tickets)</option>
            <option value="zoho_books">Zoho Books (Finance)</option>
            <option value="linkedin">LinkedIn (Social Marketing)</option>
            <option value="facebook">Facebook (Social Marketing)</option>
            <option value="instagram">Instagram (Social Marketing)</option>
          </Select>

          <Input
            label="Account identifier"
            required
            placeholder="e.g. support@company.com"
            value={connAccount}
            onChange={(e) => setConnAccount(e.target.value)}
          />

          <Input
            label="Access token or app password"
            type="password"
            showPasswordToggle
            required
            placeholder="Paste token or App Password"
            value={connToken}
            onChange={(e) => setConnToken(e.target.value)}
          />

          <div className="flex flex-wrap items-center justify-between gap-2 pt-2">
            <Button
              type="button"
              variant="outline"
              size="sm"
              loading={authorizeConn.isPending}
              onClick={() => handleOAuthConnect(connProvider)}
            >
              Connect with OAuth
            </Button>
            <div className="flex gap-2">
              <Button
                type="button"
                variant="ghost"
                onClick={() => setConnectModalOpen(false)}
              >
                Cancel
              </Button>
              <Button type="submit" size="sm" loading={directConnect.isPending}>
                Save connection
              </Button>
            </div>
          </div>
        </form>
      </Dialog>

      <Dialog open={wfModalOpen} onOpenChange={setWfModalOpen} title={`New workflow in ${dept.name}`}>
        <form onSubmit={handleCreateDeptWorkflow} className="space-y-4">
          {wfCreateError && <Alert kind="error">{wfCreateError}</Alert>}
          <Input
            label="Workflow name"
            required
            placeholder="e.g. Inbound Triage"
            value={wfName}
            onChange={(e) => setWfName(e.target.value)}
          />
          <Input
            label="Description (optional)"
            placeholder="What does this workflow automate?"
            value={wfDesc}
            onChange={(e) => setWfDesc(e.target.value)}
          />
          <div className="flex flex-wrap items-center justify-between gap-2">
            <Button
              type="button"
              variant="ghost"
              size="sm"
              onClick={() => {
                setWfModalOpen(false);
                setActiveTab('templates');
              }}
            >
              Browse templates
            </Button>
            <div className="flex justify-end gap-2">
              <Button type="button" variant="ghost" size="sm" onClick={() => setWfModalOpen(false)}>
                Cancel
              </Button>
              <Button type="submit" size="sm" loading={createWorkflow.isPending}>
                Create and open builder
              </Button>
            </div>
          </div>
        </form>
      </Dialog>

      <Dialog open={editModalOpen} onOpenChange={setEditModalOpen} title="Edit department">
        <form onSubmit={handleSaveEdit} className="space-y-4">
          {editError && <Alert kind="error">{editError}</Alert>}
          <Input
            label="Name"
            required
            value={editName}
            onChange={(e) => setEditName(e.target.value)}
          />
          <Input
            label="Description"
            value={editDesc}
            onChange={(e) => setEditDesc(e.target.value)}
          />
          <div className="grid grid-cols-1 gap-4 sm:grid-cols-2">
            <Select
              label="Department type"
              value={editDeptType}
              onChange={(e) => setEditDeptType(e.target.value as DepartmentType)}
            >
              {DEPT_TYPE_CHOICES.map((opt) => (
                <option key={opt.value} value={opt.value}>
                  {opt.label}
                </option>
              ))}
            </Select>
            <Select
              label="Timezone"
              value={editTimezone}
              onChange={(e) => setEditTimezone(e.target.value)}
            >
              {timezoneOptions.map((tz) => (
                <option key={tz} value={tz}>
                  {tz}
                </option>
              ))}
            </Select>
          </div>
          <Input
            label="Monthly AI cost cap (USD)"
            type="number"
            min="0"
            step="0.01"
            placeholder="Leave blank for shared company cap"
            value={editCap}
            onChange={(e) => setEditCap(e.target.value)}
          />

          <fieldset className="space-y-2.5 rounded-[var(--radius-lg)] border border-[var(--border)] p-4">
            <legend className="px-1 text-[13px] font-medium text-[var(--text)]">
              Governance
            </legend>
            <label className="flex cursor-pointer items-center gap-2.5 text-[13px] text-[var(--text)]">
              <input
                type="checkbox"
                checked={editSettings.require_human_review}
                onChange={(e) =>
                  setEditSettings((prev) => ({
                    ...prev,
                    require_human_review: e.target.checked,
                  }))
                }
              />
              Require human review on low-confidence AI outputs
            </label>
            <label className="flex cursor-pointer items-center gap-2.5 text-[13px] text-[var(--text)]">
              <input
                type="checkbox"
                checked={editSettings.mandatory_human_approval}
                onChange={(e) =>
                  setEditSettings((prev) => ({
                    ...prev,
                    mandatory_human_approval: e.target.checked,
                  }))
                }
              />
              Mandatory human approval gate before external actions
            </label>
            <label className="flex cursor-pointer items-center gap-2.5 text-[13px] text-[var(--text)]">
              <input
                type="checkbox"
                checked={editSettings.financial_policy_strict}
                onChange={(e) =>
                  setEditSettings((prev) => ({
                    ...prev,
                    financial_policy_strict: e.target.checked,
                  }))
                }
              />
              Strict financial policy enforcement
            </label>
            <label className="flex cursor-pointer items-center gap-2.5 text-[13px] text-[var(--text)]">
              <input
                type="checkbox"
                checked={editSettings.auto_triage_enabled}
                onChange={(e) =>
                  setEditSettings((prev) => ({
                    ...prev,
                    auto_triage_enabled: e.target.checked,
                  }))
                }
              />
              Enable automated inbound triage
            </label>
          </fieldset>

          <div className="flex justify-end gap-2">
            <Button type="button" variant="ghost" size="sm" onClick={() => setEditModalOpen(false)}>
              Cancel
            </Button>
            <Button type="submit" size="sm" loading={updateDept.isPending}>
              Save changes
            </Button>
          </div>
        </form>
      </Dialog>

      <ConfirmDialog
        open={Boolean(confirmStatusAction)}
        onOpenChange={(open) => {
          if (!open) setConfirmStatusAction(null);
        }}
        title={
          confirmStatusAction === 'archive' ? 'Archive department?' : 'Deactivate department?'
        }
        description={
          confirmStatusAction === 'archive'
            ? `Archiving ${dept.name} pauses published workflows and makes the department read-only until reactivated.`
            : `Deactivating ${dept.name} temporarily pauses active workflows in this department.`
        }
        confirmLabel={confirmStatusAction === 'archive' ? 'Archive department' : 'Deactivate'}
        variant={confirmStatusAction === 'archive' ? 'danger' : 'primary'}
        loading={Boolean(statusLoadingAction)}
        onConfirm={() => {
          if (confirmStatusAction) void handleStatusAction(confirmStatusAction);
        }}
      />

      <ConfirmDialog
        open={Boolean(disconnectTarget)}
        onOpenChange={(open) => {
          if (!open) setDisconnectTarget(null);
        }}
        title="Disconnect connection?"
        description={`Disconnecting ${disconnectTarget?.label ?? 'this service'} will erase stored credentials and automatically pause any published workflows in ${dept.name} that use it.`}
        confirmLabel="Disconnect and pause workflows"
        loading={revokeConn.isPending}
        onConfirm={handleConfirmDisconnect}
      />

      <ConfirmDialog
        open={Boolean(deleteConnTarget)}
        onOpenChange={(open) => {
          if (!open) setDeleteConnTarget(null);
        }}
        title="Delete connection permanently?"
        description={
          deleteConnTarget
            ? `Permanently delete ${deleteConnTarget.label} from ${dept.name}? Published workflows using it will be paused.`
            : ''
        }
        confirmLabel="Delete Connection"
        variant="danger"
        loading={deleteConn.isPending}
        onConfirm={handleConfirmDeleteConnection}
      />

      <ConfirmDialog
        open={Boolean(deleteWfTarget)}
        onOpenChange={(open) => {
          if (!open) setDeleteWfTarget(null);
        }}
        title="Delete workflow?"
        description={
          deleteWfTarget
            ? `Remove "${deleteWfTarget.name}" from ${dept.name}?`
            : ''
        }
        confirmLabel="Delete workflow"
        variant="danger"
        loading={deleteWorkflow.isPending}
        onConfirm={async () => {
          if (!deleteWfTarget) return;
          try {
            await deleteWorkflow.mutateAsync(deleteWfTarget.id);
            toast({ title: `Deleted "${deleteWfTarget.name}"`, variant: 'success' });
            setDeleteWfTarget(null);
            void refetch();
          } catch (err) {
            toast({
              title: 'Could not delete workflow',
              description: getErrorMessage(err),
              variant: 'danger',
            });
          }
        }}
      />

      <Dialog
        open={copilotOpen}
        onOpenChange={(open) => {
          setCopilotOpen(open);
          if (!open) setCopilotError(null);
        }}
        title="AI Workflow Copilot"
        description={`Describe what you want to automate in ${dept.name} (English or Roman Urdu) and Coreflow will generate and open a ready-to-edit workflow.`}
      >
        <div className="space-y-4">
          {copilotError && <Alert kind="error">{copilotError}</Alert>}
          <div className="flex flex-wrap gap-1.5">
            {[
              'When an invoice email with a PDF arrives, extract vendor, amount, and red flags; require approval if flagged, then create a Zoho Books bill.',
              'When a support email arrives, search our knowledge base, draft a reply, require approval if refund or high priority, then send a Gmail reply.',
              'Every Monday at 09:00, gather operations summary, draft a weekly report, and post it to Slack.',
            ].map((example) => (
              <button
                key={example}
                type="button"
                onClick={() => setCopilotPrompt(example)}
                className="rounded-full border border-[var(--border)] bg-[var(--surface-muted)] px-2.5 py-1 text-left text-[11px] text-[var(--text-muted)] transition hover:border-[var(--primary)] hover:text-[var(--text)] cursor-pointer"
              >
                {example.slice(0, 62)}…
              </button>
            ))}
          </div>
          <Textarea
            label="What should this workflow do?"
            rows={4}
            placeholder="e.g. When a support email arrives asking for a refund over $200, require reviewer approval before sending a Gmail reply..."
            value={copilotPrompt}
            onChange={(e) => setCopilotPrompt(e.target.value)}
          />
          <div className="flex items-center justify-end gap-2">
            <Button
              type="button"
              variant="secondary"
              onClick={() => setCopilotOpen(false)}
              disabled={generateCopilot.isPending || createWorkflow.isPending}
            >
              Cancel
            </Button>
            <Button
              type="button"
              loading={generateCopilot.isPending || createWorkflow.isPending}
              onClick={async () => {
                const cleanPrompt = copilotPrompt.trim();
                if (cleanPrompt.length < 8) {
                  setCopilotError(
                    'Please describe what you want the workflow to do (at least 8 characters).',
                  );
                  return;
                }
                setCopilotError(null);
                try {
                  const res = await generateCopilot.mutateAsync({ prompt: cleanPrompt });
                  const created = await createWorkflow.mutateAsync({
                    name: res.suggested_name || 'AI Generated Workflow',
                    description: res.summary,
                    definition: res.definition,
                  });
                  setCopilotOpen(false);
                  setCopilotPrompt('');
                  toast({
                    title: 'Workflow generated by AI Copilot',
                    description: `${res.summary} (${res.provider} / ${res.model})`,
                    variant: 'success',
                  });
                  navigate(`/departments/${departmentId}/workflows/${created.id}`);
                } catch (err) {
                  setCopilotError(getErrorMessage(err));
                }
              }}
            >
              <Sparkles className="h-3.5 w-3.5" />
              Generate &amp; open workflow
            </Button>
          </div>
        </div>
      </Dialog>
    </div>
  );
}
