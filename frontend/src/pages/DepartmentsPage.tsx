import { useMemo, useState, type FormEvent } from 'react';
import { useNavigate } from 'react-router-dom';
import { Building2, PauseCircle, Plug, Plus, Search, Users, Workflow } from 'lucide-react';
import {
  Alert,
  Badge,
  Button,
  Dialog,
  EmptyState,
  ErrorState,
  Input,
  PageHeader,
  RoleBadge,
  Select,
  Skeleton,
} from '../components/kit';
import { getErrorMessage } from '../lib/api';
import {
  useCreateDepartment,
  useDepartments,
  useDepartmentTemplates,
  type DepartmentTemplate,
  type DepartmentType,
} from '../lib/departmentsApi';
import { departmentIcon } from '../lib/departmentIcons';
import { useActiveTenant } from '../lib/hooks';
import { useAllDeptWorkflows } from '../lib/deptWorkflowsApi';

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

const CODE_REGEX = /^[a-z0-9-]+$/;

export default function DepartmentsPage() {
  const navigate = useNavigate();
  const { active } = useActiveTenant();
  const canManage = active?.role === 'owner' || active?.role === 'admin';

  const [showArchived, setShowArchived] = useState(false);
  const [searchQuery, setSearchQuery] = useState('');
  const [createOpen, setCreateOpen] = useState(false);

  const [name, setName] = useState('');
  const [code, setCode] = useState('');
  const [codeError, setCodeError] = useState<string | null>(null);
  const [description, setDescription] = useState('');
  const [selectedTemplate, setSelectedTemplate] = useState('');
  const [departmentType, setDepartmentType] = useState<DepartmentType>('operations');
  const [timezone, setTimezone] = useState('Asia/Karachi');
  const [costCap, setCostCap] = useState('');

  const { data: departments, isLoading, error, refetch } = useDepartments(showArchived);
  const { data: templates } = useDepartmentTemplates();
  const { data: workflows } = useAllDeptWorkflows();
  const createMutation = useCreateDepartment();

  const pausedByDept = useMemo(() => {
    const map = new Map<string, number>();
    for (const wf of workflows ?? []) {
      if (wf.department_id && wf.status === 'paused') {
        map.set(wf.department_id, (map.get(wf.department_id) ?? 0) + 1);
      }
    }
    return map;
  }, [workflows]);

  const filtered = useMemo(() => {
    if (!departments) return [];
    if (!searchQuery.trim()) return departments;
    const q = searchQuery.toLowerCase();
    return departments.filter(
      (d) =>
        d.name.toLowerCase().includes(q) ||
        d.code.toLowerCase().includes(q) ||
        (d.description && d.description.toLowerCase().includes(q)),
    );
  }, [departments, searchQuery]);

  const applyTemplate = (tpl: DepartmentTemplate) => {
    setSelectedTemplate(tpl.key);
    setName(tpl.name);
    setCode(tpl.code.toLowerCase());
    setCodeError(null);
    setDescription(tpl.description);
    if (DEPT_TYPE_CHOICES.some((c) => c.value === tpl.key)) {
      setDepartmentType(tpl.key as DepartmentType);
    }
  };

  const resetModal = () => {
    setName('');
    setCode('');
    setCodeError(null);
    setDescription('');
    setSelectedTemplate('');
    setDepartmentType('operations');
    setTimezone('Asia/Karachi');
    setCostCap('');
    setCreateOpen(false);
  };

  const handleCreate = async (e: FormEvent) => {
    e.preventDefault();
    if (!name.trim()) return;
    const trimmedCode = code.trim();
    if (trimmedCode && !CODE_REGEX.test(trimmedCode)) {
      setCodeError('Department code must contain only lowercase letters, numbers, and hyphens.');
      return;
    }
    setCodeError(null);

    const parsedCap = costCap.trim() ? Number(costCap) : null;
    try {
      const created = await createMutation.mutateAsync({
        name: name.trim(),
        code: trimmedCode || undefined,
        description: description.trim() || undefined,
        template_key: selectedTemplate || undefined,
        department_type: departmentType,
        timezone: timezone.trim() || 'Asia/Karachi',
        monthly_ai_cost_cap_usd: parsedCap !== null && !Number.isNaN(parsedCap) ? parsedCap : null,
      });
      resetModal();
      navigate(`/departments/${created.id}`);
    } catch {
    }
  };

  return (
    <div className="space-y-6">
      <PageHeader
        title="Departments"
        description="Each department keeps its own members, mailboxes, workflows and AI budget."
        actions={
          canManage ? (
            <Button onClick={() => setCreateOpen(true)}>
              <Plus className="h-4 w-4" />
              New department
            </Button>
          ) : undefined
        }
      />

      <div className="flex flex-col gap-3 sm:flex-row sm:items-center sm:justify-between">
        <div className="relative w-full sm:max-w-sm">
          <Search className="pointer-events-none absolute z-10 left-3 top-1/2 h-4 w-4 -translate-y-1/2 text-[var(--text-subtle)]" />
          <Input
            aria-label="Search departments"
            placeholder="Search departments"
            value={searchQuery}
            onChange={(e) => setSearchQuery(e.target.value)}
            className="pl-9"
          />
        </div>

        <label className="inline-flex cursor-pointer select-none items-center gap-2 text-[13px] text-[var(--text-muted)]">
          <input
            type="checkbox"
            checked={showArchived}
            onChange={(e) => setShowArchived(e.target.checked)}
          />
          Show archived
        </label>
      </div>

      {isLoading ? (
        <div className="grid grid-cols-1 gap-4 sm:grid-cols-2 xl:grid-cols-3" aria-label="Loading departments">
          {[1, 2, 3].map((i) => (
            <div key={i} className="space-y-4 rounded-[var(--radius-xl)] border border-[var(--border)] bg-[var(--surface)] p-5">
              <Skeleton className="h-5 w-2/3" />
              <Skeleton className="h-4 w-full" />
              <div className="flex gap-2">
                <Skeleton className="h-6 w-20" />
                <Skeleton className="h-6 w-24" />
              </div>
            </div>
          ))}
        </div>
      ) : error ? (
        <ErrorState
          title="Could not load departments"
          message={getErrorMessage(error)}
          onRetry={() => void refetch()}
        />
      ) : filtered.length === 0 ? (
        <EmptyState
          icon={Building2}
          title={searchQuery ? 'No matching departments' : 'No departments yet'}
          description={
            searchQuery
              ? 'Try clearing your search query or showing archived departments.'
              : canManage
                ? 'Create your first department to isolate mailboxes, members, and AI workflows.'
                : 'You are not assigned to any department yet. Ask your company admin to assign you.'
          }
          action={
            canManage && !searchQuery ? (
              <Button variant="primary" size="sm" onClick={() => setCreateOpen(true)}>
                <Plus className="h-4 w-4" />
                New department
              </Button>
            ) : undefined
          }
        />
      ) : (
        <div className="grid grid-cols-1 gap-4 sm:grid-cols-2 xl:grid-cols-3">
          {filtered.map((dept) => {
            const Icon = departmentIcon(dept.department_type);
            const pausedCount = pausedByDept.get(dept.id) ?? 0;
            const myRole = dept.my_effective_role ?? active?.role;
            const statusLower = String(dept.status).toLowerCase();
            const statusVariant =
              statusLower === 'active'
                ? 'success'
                : statusLower === 'inactive'
                  ? 'warning'
                  : 'neutral';

            return (
              <div
                key={dept.id}
                role="link"
                tabIndex={0}
                aria-label={`Open ${dept.name} department`}
                className="flex cursor-pointer flex-col rounded-[var(--radius-xl)] border border-[var(--border)] bg-[var(--surface)] shadow-[var(--shadow-xs)] transition-[border-color,box-shadow] duration-150 hover:border-[var(--border-hover)] hover:shadow-[var(--shadow-md)] focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-[var(--primary)]"
                onClick={() => navigate(`/departments/${dept.id}`)}
                onKeyDown={(e) => {
                  if (e.key === 'Enter' || e.key === ' ') {
                    e.preventDefault();
                    navigate(`/departments/${dept.id}`);
                  }
                }}
              >
                <div className="flex-1 p-5">
                  <div className="flex items-start gap-3">
                    <span className="flex h-9 w-9 shrink-0 items-center justify-center rounded-[var(--radius-lg)] bg-[var(--primary-soft)] text-[var(--primary)]">
                      <Icon className="h-[18px] w-[18px]" />
                    </span>
                    <div className="min-w-0 flex-1">
                      <h3 className="truncate text-[15px] font-semibold text-[var(--text)]">
                        {dept.name}
                      </h3>
                      <span className="font-mono text-xs text-[var(--text-subtle)]">{dept.code}</span>
                    </div>
                    <Badge variant={statusVariant} className="shrink-0 capitalize">
                      {dept.status}
                    </Badge>
                  </div>

                  {dept.description && (
                    <p className="mt-3 line-clamp-2 text-[13px] leading-relaxed text-[var(--text-muted)]">
                      {dept.description}
                    </p>
                  )}

                  {pausedCount > 0 && (
                    <Badge variant="warning" className="mt-3">
                      <PauseCircle className="h-3 w-3" />
                      {pausedCount} paused
                    </Badge>
                  )}
                </div>

                <div className="flex items-center justify-between gap-3 border-t border-[var(--border)] px-5 py-3 text-xs text-[var(--text-muted)]">
                  <div className="flex items-center gap-4 tabular-nums">
                    <span
                      className="inline-flex items-center gap-1.5"
                      title={`${dept.member_count} ${dept.member_count === 1 ? 'member' : 'members'}`}
                    >
                      <Users className="h-3.5 w-3.5 text-[var(--text-subtle)]" aria-label="Members" />
                      {dept.member_count}
                    </span>
                    <span
                      className="inline-flex items-center gap-1.5"
                      title={`${dept.connection_count} connections`}
                    >
                      <Plug className="h-3.5 w-3.5 text-[var(--text-subtle)]" aria-label="Connections" />
                      {dept.connection_count}
                    </span>
                    <span
                      className="inline-flex items-center gap-1.5"
                      title={`${dept.active_workflow_count} of ${dept.workflow_count} workflows active`}
                    >
                      <Workflow
                        className="h-3.5 w-3.5 text-[var(--text-subtle)]"
                        aria-label="Active workflows"
                      />
                      {dept.active_workflow_count}/{dept.workflow_count}
                    </span>
                  </div>
                  {myRole && <RoleBadge role={myRole} />}
                </div>
              </div>
            );
          })}
        </div>
      )}

      <Dialog
        open={createOpen}
        onOpenChange={(open) => {
          if (!open) resetModal();
          else setCreateOpen(true);
        }}
        title="Create department"
        description="Start from a recommended template or create a custom one."
      >
        <form onSubmit={handleCreate} className="space-y-4">
          {templates && templates.length > 0 && (
            <div className="space-y-1.5">
              <span className="block text-[13px] font-medium text-[var(--text)]">
                Starter templates
              </span>
              <div className="flex flex-wrap gap-1.5">
                {templates.map((tpl) => {
                  const selected = selectedTemplate === tpl.key;
                  return (
                    <button
                      key={tpl.key}
                      type="button"
                      onClick={() => applyTemplate(tpl)}
                      aria-pressed={selected}
                      className={`inline-flex h-8 items-center rounded-[var(--radius-md)] border px-2.5 text-[13px] transition-colors cursor-pointer ${
                        selected
                          ? 'border-[var(--primary)] bg-[var(--primary-soft)] text-[var(--primary)]'
                          : 'border-[var(--border)] text-[var(--text-muted)] hover:border-[var(--border-hover)] hover:text-[var(--text)]'
                      }`}
                    >
                      {tpl.name}
                    </button>
                  );
                })}
              </div>
            </div>
          )}

          {createMutation.isError && (
            <Alert kind="error">{getErrorMessage(createMutation.error)}</Alert>
          )}
          {codeError && <Alert kind="error">{codeError}</Alert>}

          <Input
            label="Department name"
            required
            placeholder="e.g. Customer Support"
            value={name}
            onChange={(e) => setName(e.target.value)}
          />
          <Input
            label="Department code (optional)"
            placeholder="e.g. support"
            hint="Lowercase letters, numbers, or hyphens. Unique per company."
            error={codeError ?? undefined}
            value={code}
            onChange={(e) => {
              setCode(e.target.value);
              if (codeError) setCodeError(null);
            }}
          />
          <div className="grid grid-cols-1 gap-4 sm:grid-cols-2">
            <Select
              label="Department type"
              value={departmentType}
              onChange={(e) => setDepartmentType(e.target.value as DepartmentType)}
            >
              {DEPT_TYPE_CHOICES.map((opt) => (
                <option key={opt.value} value={opt.value}>
                  {opt.label}
                </option>
              ))}
            </Select>
            <Select
              label="Timezone"
              value={timezone}
              onChange={(e) => setTimezone(e.target.value)}
            >
              {TIMEZONE_CHOICES.map((tz) => (
                <option key={tz} value={tz}>
                  {tz}
                </option>
              ))}
            </Select>
          </div>
          <Input
            label="Description (optional)"
            placeholder="What workflows and mailboxes belong here?"
            value={description}
            onChange={(e) => setDescription(e.target.value)}
          />
          <Input
            label="Monthly AI cost cap in USD (optional)"
            type="number"
            min="0"
            step="0.01"
            placeholder="Leave blank for shared company cap"
            value={costCap}
            onChange={(e) => setCostCap(e.target.value)}
          />

          <div className="flex justify-end gap-2 pt-2">
            <Button type="button" variant="secondary" onClick={resetModal}>
              Cancel
            </Button>
            <Button type="submit" loading={createMutation.isPending}>
              Create department
            </Button>
          </div>
        </form>
      </Dialog>
    </div>
  );
}
