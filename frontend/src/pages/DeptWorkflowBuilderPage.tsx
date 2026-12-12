import { useCallback, useEffect, useMemo, useRef, useState, type DragEvent } from 'react';
import { useNavigate, useParams } from 'react-router-dom';
import {
  addEdge,
  applyEdgeChanges,
  applyNodeChanges,
  Background,
  BackgroundVariant,
  ConnectionLineType,
  Controls,
  MiniMap,
  ReactFlow,
  type Connection,
  type Edge,
  type EdgeChange,
  type Node,
  type NodeChange,
  type ReactFlowInstance,
} from '@xyflow/react';
import '@xyflow/react/dist/style.css';
import {
  AlertTriangle,
  ArrowLeft,
  CheckCircle2,
  ChevronDown,
  FlaskConical,
  History,
  Layers,
  Pause,
  Play,
  RotateCcw,
  Save,
  Send,
  SlidersHorizontal,
  Sparkles,
  Trash2,
  Workflow,
  X,
  Zap,
} from 'lucide-react';
import { ActionParamFields } from '../components/ActionParamFields';
import { CustomWorkflowNode } from '../components/CustomWorkflowNode';
import { LabelsField } from '../components/LabelsField';
import { ScheduleEditor } from '../components/ScheduleEditor';
import { SchemaField } from '../components/SchemaField';
import {
  Alert,
  Badge,
  Button,
  Dialog,
  ErrorState,
  Input,
  PanelEmpty,
  Select,
  Skeleton,
  StatusDot,
  Textarea,
  useToast,
} from '../components/kit';
import { paramsForAction } from '../lib/actionParams';
import { getErrorMessage } from '../lib/api';
import { useConnections } from '../lib/connectionsApi';
import { useDepartmentDashboard } from '../lib/departmentsApi';
import {
  useDeptRunDetail,
  useDeptWorkflow,
  useDeptWorkflowLifecycle,
  useDeptWorkflowRuns,
  useDeptWorkflowVersions,
  useEvaluateDeptWorkflow,
  useGenerateWorkflowCopilot,
  useReplayDeptRun,
  useRestoreDeptWorkflowVersion,
  useTestDeptAi,
  useUpdateDeptWorkflow,
  type AiTestResponse,
  type DeptWorkflowEvalOut,
} from '../lib/deptWorkflowsApi';
import { useActiveTenant } from '../lib/hooks';
import {
  validateNodeConfig,
  type DeptTriggerConfig,
  type DeptWorkflowDefinition,
  type DeptWorkflowEdge,
  type DeptWorkflowNode,
} from '../lib/scheduleUtils';
import { formatDuration, runTone, statusLabel, timeAgo } from '../lib/runStatus';
import { useTheme } from '../lib/themeContext';
import { STEP_GROUPS, stepMeta } from '../lib/workflowSteps';

const NODE_TYPES = { custom: CustomWorkflowNode };

const STATUS_BADGE: Record<string, 'neutral' | 'warning' | 'success'> = {
  draft: 'neutral',
  in_review: 'warning',
  active: 'success',
  paused: 'warning',
};

function edgeStyle(label: string | null | undefined): Partial<Edge> {
  return {
    type: 'smoothstep',
    style: {
      stroke:
        label === 'true'
          ? 'var(--success)'
          : label === 'false'
            ? 'var(--danger)'
            : 'var(--text-subtle)',
      strokeWidth: 1.75,
    },
  };
}

function StepPalette({
  onAdd,
  draggable = false,
}: {
  onAdd: (type: DeptWorkflowNode['type']) => void;
  draggable?: boolean;
}) {
  return (
    <div className="space-y-5">
      {STEP_GROUPS.map((group) => (
        <div key={group.title}>
          <h3 className="px-2 text-xs font-medium text-[var(--text-subtle)]">{group.title}</h3>
          <div className="mt-1.5 space-y-0.5">
            {group.items.map((item) => {
              const Icon = item.icon;
              return (
                <button
                  key={item.type}
                  type="button"
                  draggable={draggable}
                  onDragStart={(e) => {
                    e.dataTransfer.setData('application/opsmind-node', item.type);
                    e.dataTransfer.effectAllowed = 'move';
                  }}
                  onClick={() => onAdd(item.type)}
                  className={`flex w-full items-center gap-3 rounded-[var(--radius-lg)] p-2 text-left transition-colors hover:bg-[var(--surface-muted)] ${
                    draggable ? 'cursor-grab active:cursor-grabbing' : 'cursor-pointer'
                  }`}
                >
                  <span
                    className={`flex h-8 w-8 shrink-0 items-center justify-center rounded-[var(--radius-md)] ${item.tone}`}
                  >
                    <Icon className="h-4 w-4" />
                  </span>
                  <span className="min-w-0">
                    <span className="block text-[13px] font-medium text-[var(--text)]">
                      {item.label}
                    </span>
                    <span className="block text-xs leading-snug text-[var(--text-subtle)]">
                      {item.description}
                    </span>
                  </span>
                </button>
              );
            })}
          </div>
        </div>
      ))}
    </div>
  );
}

function toFlowNodes(nodes: DeptWorkflowNode[]): Node[] {
  return nodes.map((n, idx) => ({
    id: n.id,
    type: 'custom',
    position: n.position ?? { x: 100 + (idx % 3) * 300, y: 100 + Math.floor(idx / 3) * 160 },
    data: { ...n, label: n.label || n.id },
  }));
}

function toFlowEdges(edges: DeptWorkflowEdge[]): Edge[] {
  return edges.map((e, idx) => ({
    id: `e_${idx}_${e.source}_${e.target}`,
    source: e.source,
    target: e.target,
    sourceHandle: e.label ?? undefined,
    label: e.label ?? undefined,
    ...edgeStyle(e.label),
  }));
}

export default function DeptWorkflowBuilderPage() {
  const { id: deptId = '', wfId = '' } = useParams<{ id: string; wfId: string }>();
  const navigate = useNavigate();
  const { theme } = useTheme();
  const { toast } = useToast();
  const { active } = useActiveTenant();

  const dashQuery = useDepartmentDashboard(deptId);
  const wfQuery = useDeptWorkflow(deptId, wfId);
  const connsQuery = useConnections(deptId);
  const runsQuery = useDeptWorkflowRuns(deptId, wfId);
  const updateWf = useUpdateDeptWorkflow(deptId, wfId);
  const lifecycle = useDeptWorkflowLifecycle(deptId, wfId);
  const evalWf = useEvaluateDeptWorkflow(deptId, wfId);
  const replayRun = useReplayDeptRun(deptId, wfId);
  const testAi = useTestDeptAi(deptId);
  const generateCopilot = useGenerateWorkflowCopilot(deptId);

  const rfInstanceRef = useRef<ReactFlowInstance | null>(null);
  const nodeSeqRef = useRef(0);
  const [syncedKey, setSyncedKey] = useState('');
  const [trigger, setTrigger] = useState<DeptTriggerConfig>({ type: 'manual' });
  const [nodes, setNodes] = useState<Node[]>([]);
  const [edges, setEdges] = useState<Edge[]>([]);
  const [inspectorMode, setInspectorMode] = useState<'trigger' | 'node'>('trigger');
  const [selectedNodeId, setSelectedNodeId] = useState<string | null>(null);
  const [reviewComment, setReviewComment] = useState('');
  const [aiSampleInput, setAiSampleInput] = useState('Customer asks for invoice #4029 refund.');
  const [aiTestResult, setAiTestResult] = useState<AiTestResponse | null>(null);
  const [selectedRunId, setSelectedRunId] = useState<string | null>(null);
  const [runsOpen, setRunsOpen] = useState(false);
  const [versionsOpen, setVersionsOpen] = useState(false);
  const [preflightResult, setPreflightResult] = useState<DeptWorkflowEvalOut | null>(null);
  const [runNowOpen, setRunNowOpen] = useState(false);
  const [runNowRecipient, setRunNowRecipient] = useState('');
  const [runNowSubject, setRunNowSubject] = useState<string | null>(null);
  const [runNowBody, setRunNowBody] = useState<string | null>(null);
  const [runNowForceRepublish, setRunNowForceRepublish] = useState(false);
  const isMarketingDept = dashQuery.data?.department.department_type === 'marketing';
  const effectiveRunNowSubject =
    runNowSubject ??
    (isMarketingDept ? 'Weekly Product & Brand Highlight' : 'Duplicate invoice refund request for $400');
  const effectiveRunNowBody =
    runNowBody ??
    (isMarketingDept
      ? 'Share an engaging update highlighting our latest workflow automation features and invite followers to try it out.'
      : 'Hi team, I was charged twice 5 days ago on order #ORD-901 and need a $400 refund. What is your refund SLA and eligibility?');
  const [issuesOpen, setIssuesOpen] = useState(false);
  const [copilotOpen, setCopilotOpen] = useState(false);
  const [copilotPrompt, setCopilotPrompt] = useState('');
  const [copilotError, setCopilotError] = useState<string | null>(null);
  const [mobilePaletteOpen, setMobilePaletteOpen] = useState(false);
  const [mobileInspectorOpen, setMobileInspectorOpen] = useState(false);

  const runDetailQuery = useDeptRunDetail(deptId, selectedRunId);
  const versionsQuery = useDeptWorkflowVersions(deptId, wfId, versionsOpen);
  const restoreVersion = useRestoreDeptWorkflowVersion(deptId, wfId);

  const wf = wfQuery.data;
  const syncToken = wf ? `${wf.id}:${wf.version}:${wf.updated_at}` : '';
  const dirtyRef = useRef(false);
  const baselinePendingRef = useRef(false);
  const [hydrateTick, setHydrateTick] = useState(0);
  useEffect(() => {
    if (wf && syncToken && syncToken !== syncedKey) {
      if (dirtyRef.current) return;
      setSyncedKey(syncToken);
      baselinePendingRef.current = true;
      setHydrateTick((n) => n + 1);
      setTrigger(wf.definition?.trigger ?? { type: 'manual' });
      setNodes(toFlowNodes(wf.definition?.nodes ?? []));
      setEdges(toFlowEdges(wf.definition?.edges ?? []));
    }
  }, [wf, syncToken, syncedKey]);

  const dept = dashQuery.data?.department;
  const deptTimezone = (dept as { timezone?: string } | undefined)?.timezone ?? 'Asia/Karachi';
  const isCompanyAdmin = active?.role === 'owner' || active?.role === 'admin';
  const effRole = isCompanyAdmin ? 'admin' : dept?.my_effective_role ?? active?.role ?? 'viewer';
  const canEdit = isCompanyAdmin || effRole === 'admin' || effRole === 'builder';
  const canReview = isCompanyAdmin || effRole === 'admin' || effRole === 'reviewer';
  const canAdmin = isCompanyAdmin || effRole === 'admin';
  const isCanvasEditable = canEdit && wf?.status !== 'in_review';

  const connectedProviders = useMemo(() => {
    const set = new Set<string>();
    for (const c of connsQuery.data ?? []) {
      if (c.status === 'CONNECTED') set.add(c.provider.toLowerCase());
    }
    return set;
  }, [connsQuery.data]);

  const availableEventSources = useMemo(() => {
    const out: { value: string; label: string }[] = [];
    if (connectedProviders.has('gmail')) out.push({ value: 'gmail.new_email', label: 'Gmail: New Email' });
    if (connectedProviders.has('slack')) out.push({ value: 'slack.message', label: 'Slack: New Message' });
    return out;
  }, [connectedProviders]);

  const availableActions = useMemo(() => {
    const out: { value: string; label: string }[] = [];
    if (connectedProviders.has('gmail')) {
      out.push({ value: 'gmail.send_reply', label: 'Gmail: Send Reply' });
      out.push({ value: 'gmail.send_email', label: 'Gmail: Send Email' });
    }
    if (connectedProviders.has('slack')) {
      out.push({ value: 'slack.post_message', label: 'Slack: Post Message' });
    }
    if (connectedProviders.has('hubspot')) {
      out.push({ value: 'hubspot.create_ticket', label: 'HubSpot: Create Ticket' });
      out.push({ value: 'hubspot.update_ticket', label: 'HubSpot: Update Ticket' });
      out.push({ value: 'hubspot.create_contact', label: 'HubSpot: Create Contact' });
    }
    if (connectedProviders.has('zoho_books')) {
      out.push({ value: 'zoho_books.create_bill', label: 'Zoho Books: Create Vendor Bill' });
    }
    if (connectedProviders.has('google_calendar')) {
      out.push({ value: 'google_calendar.create_event', label: 'Google Calendar: Schedule Meeting' });
    }
    if (connectedProviders.has('google_drive')) {
      out.push({ value: 'google_drive.upload_file', label: 'Google Drive: Upload File' });
    }
    if (connectedProviders.has('google_sheets')) {
      out.push({ value: 'sheets.append_row', label: 'Google Sheets: Append Row (Read-Only Export)' });
    }
    if (connectedProviders.has('linkedin')) {
      out.push({ value: 'linkedin.create_post', label: 'LinkedIn: Create Post' });
    }
    if (connectedProviders.has('facebook')) {
      out.push({ value: 'facebook.create_post', label: 'Facebook: Create Page Post' });
    }
    if (connectedProviders.has('instagram')) {
      out.push({ value: 'instagram.create_post', label: 'Instagram: Create Post' });
    }
    return out;
  }, [connectedProviders]);

  const definitionNodes: DeptWorkflowNode[] = useMemo(
    () =>
      nodes.map((n) => {
        const d = n.data as Record<string, unknown>;
        const nodeType = (d.type as DeptWorkflowNode['type']) ?? 'agent';
        const base = {
          id: n.id,
          type: nodeType,
          label: (d.label as string) ?? n.id,
          position: {
            x: Math.round(n.position?.x ?? 100),
            y: Math.round(n.position?.y ?? 100),
          },
        };

        if (nodeType === 'classify') {
          return {
            ...base,
            prompt: (d.prompt as string | null) ?? null,
            labels: (d.labels as string[] | null) ?? null,
            confidence_threshold:
              typeof d.confidence_threshold === 'number' ? d.confidence_threshold : 0,
            provider: (d.provider as DeptWorkflowNode['provider']) ?? 'auto',
            model: (d.model as string | null) ?? null,
          };
        }
        if (nodeType === 'extract') {
          return {
            ...base,
            prompt: (d.prompt as string | null) ?? null,
            output_schema: (d.output_schema as Record<string, unknown> | null) ?? null,
            confidence_threshold:
              typeof d.confidence_threshold === 'number' ? d.confidence_threshold : 0,
            provider: (d.provider as DeptWorkflowNode['provider']) ?? 'auto',
            model: (d.model as string | null) ?? null,
          };
        }
        if (nodeType === 'agent') {
          return {
            ...base,
            prompt: (d.prompt as string | null) ?? null,
            system_prompt: (d.system_prompt as string | null) ?? null,
            require_sources: typeof d.require_sources === 'boolean' ? d.require_sources : false,
            confidence_threshold:
              typeof d.confidence_threshold === 'number' ? d.confidence_threshold : 0,
            provider: (d.provider as DeptWorkflowNode['provider']) ?? 'auto',
            model: (d.model as string | null) ?? null,
          };
        }
        if (nodeType === 'retrieve') {
          return {
            ...base,
            query_template: (d.query_template as string) || '{{trigger.body}}',
            top_k: typeof d.top_k === 'number' ? d.top_k : 5,
            include_company_shared:
              typeof d.include_company_shared === 'boolean' ? d.include_company_shared : true,
            mode: (d.mode as DeptWorkflowNode['mode']) ?? 'knowledge',
          };
        }
        if (nodeType === 'condition') {
          return {
            ...base,
            expression: (d.expression as string) || 'True',
          };
        }
        if (nodeType === 'approval') {
          return {
            ...base,
            role: (d.role as DeptWorkflowNode['role']) ?? 'reviewer',
            timeout_hours: (d.timeout_hours as number | null) ?? null,
          };
        }
        if (nodeType === 'wait') {
          return {
            ...base,
            wait_seconds: typeof d.wait_seconds === 'number' ? d.wait_seconds : 60,
            until_expression: (d.until_expression as string | null) ?? null,
          };
        }
        return {
          ...base,
          action: (d.action as string) || 'gmail.send_reply',
          params: (d.params as Record<string, unknown>) ?? {},
        };
      }),
    [nodes],
  );

  const definitionEdges: DeptWorkflowEdge[] = useMemo(
    () =>
      edges.map((e) => ({
        source: e.source,
        target: e.target,
        label:
          e.sourceHandle === 'true' || e.label === 'true'
            ? 'true'
            : e.sourceHandle === 'false' || e.label === 'false'
              ? 'false'
              : null,
      })),
    [edges],
  );

  const payloadJson = useMemo(
    () => JSON.stringify({ trigger, nodes: definitionNodes, edges: definitionEdges }),
    [trigger, definitionNodes, definitionEdges],
  );
  const [baselineJson, setBaselineJson] = useState<string | null>(null);
  useEffect(() => {
    if (baselinePendingRef.current) {
      baselinePendingRef.current = false;
      setBaselineJson(payloadJson);
    }
  }, [payloadJson, hydrateTick]);
  const isDirty = baselineJson !== null && payloadJson !== baselineJson;
  useEffect(() => {
    dirtyRef.current = isDirty;
  }, [isDirty]);
  useEffect(() => {
    if (!isDirty) return undefined;
    const warn = (event: BeforeUnloadEvent) => {
      event.preventDefault();
    };
    window.addEventListener('beforeunload', warn);
    return () => window.removeEventListener('beforeunload', warn);
  }, [isDirty]);

  const nodeValidationErrors = useMemo(() => {
    const map: Record<string, string[]> = {};
    for (const dn of definitionNodes) {
      const errs = validateNodeConfig(dn, definitionEdges);
      if (errs.length > 0) map[dn.id] = errs;
    }
    return map;
  }, [definitionNodes, definitionEdges]);

  const runSteps = runDetailQuery.data?.steps;
  const displayNodes = useMemo<Node[]>(() => {
    const statusByNode = new Map((runSteps ?? []).map((step) => [step.node_id, step.status]));
    return nodes.map((n) => ({
      ...n,
      data: {
        ...n.data,
        issueCount: nodeValidationErrors[n.id]?.length ?? 0,
        runStatus: statusByNode.get(n.id),
        inspected: inspectorMode === 'node' && n.id === selectedNodeId,
      },
    }));
  }, [nodes, nodeValidationErrors, runSteps, inspectorMode, selectedNodeId]);

  const onNodesChange = useCallback((changes: NodeChange[]) => {
    setNodes((nds) => applyNodeChanges(changes, nds));
  }, []);

  const onEdgesChange = useCallback((changes: EdgeChange[]) => {
    setEdges((eds) => applyEdgeChanges(changes, eds));
  }, []);

  const onConnect = useCallback((params: Connection) => {
    const lbl = params.sourceHandle === 'true' || params.sourceHandle === 'false' ? params.sourceHandle : undefined;
    setEdges((eds) =>
      addEdge(
        {
          ...params,
          label: lbl,
          ...edgeStyle(lbl),
        },
        eds,
      ),
    );
  }, []);

  const selectedNode = definitionNodes.find((n) => n.id === selectedNodeId) ?? null;

  function patchSelectedNode(patch: Partial<DeptWorkflowNode>) {
    if (!selectedNodeId || !isCanvasEditable) return;
    setNodes((nds) =>
      nds.map((n) => (n.id === selectedNodeId ? { ...n, data: { ...n.data, ...patch } } : n)),
    );
  }

  function inspectNode(nodeId: string) {
    setSelectedNodeId(nodeId);
    setInspectorMode('node');
    setAiTestResult(null);
    setMobileInspectorOpen(true);
    void rfInstanceRef.current?.fitView({ nodes: [{ id: nodeId }], duration: 250, maxZoom: 1 });
  }

  function addNode(type: DeptWorkflowNode['type'], position?: { x: number; y: number }) {
    nodeSeqRef.current += 1;
    const nid = `${type}_${nodes.length + 1}_${nodeSeqRef.current}`;
    const defaults: Partial<DeptWorkflowNode> =
      type === 'classify'
        ? { labels: ['billing', 'query'], confidence_threshold: 0, provider: 'auto' }
        : type === 'retrieve'
          ? { query_template: '{{trigger.text}}', top_k: 5, include_company_shared: true, mode: 'knowledge' }
          : type === 'extract'
            ? { prompt: 'Extract key fields', provider: 'auto' }
            : type === 'agent'
              ? { prompt: 'Analyze input and respond', require_sources: false, provider: 'auto' }
              : type === 'condition'
                ? { expression: 'classify_1.confidence >= 0.8' }
                : type === 'approval'
                  ? { role: 'reviewer', timeout_hours: 24 }
                  : type === 'wait'
                    ? { wait_seconds: 60 }
                    : { action: availableActions[0]?.value ?? 'gmail.send_reply', params: {} };

    const newNode: Node = {
      id: nid,
      type: 'custom',
      position: position ?? { x: 160 + (nodes.length % 4) * 60, y: 120 + (nodes.length % 4) * 50 },
      data: { id: nid, type, label: nid, ...defaults },
    };
    setNodes((nds) => [...nds, newNode]);
    setSelectedNodeId(nid);
    setInspectorMode('node');
    setMobilePaletteOpen(false);
    setMobileInspectorOpen(true);
  }

  function onDragOver(event: DragEvent<HTMLDivElement>) {
    event.preventDefault();
    event.dataTransfer.dropEffect = 'move';
  }

  function onDrop(event: DragEvent<HTMLDivElement>) {
    event.preventDefault();
    if (!canEdit || wf?.status === 'in_review') return;
    const type = event.dataTransfer.getData('application/opsmind-node') as DeptWorkflowNode['type'];
    if (!type) return;
    const pos = rfInstanceRef.current?.screenToFlowPosition({
      x: event.clientX,
      y: event.clientY,
    });
    addNode(type, pos);
  }

  function buildPayload(): DeptWorkflowDefinition {
    return { trigger, nodes: definitionNodes, edges: definitionEdges };
  }

  async function handleSave() {
    try {
      await updateWf.mutateAsync({ definition: buildPayload(), expected_updated_at: wf?.updated_at });
      setBaselineJson(payloadJson);
      toast({ variant: 'success', title: 'Workflow saved' });
    } catch (err) {
      toast({ variant: 'danger', title: 'Save failed', description: getErrorMessage(err) });
    }
  }

  async function handleLifecycle(
    fn: () => Promise<unknown>,
    successTitle: string,
    saveFirst = false,
  ) {
    try {
      if (saveFirst && isDirty && isCanvasEditable) {
        await updateWf.mutateAsync({ definition: buildPayload(), expected_updated_at: wf?.updated_at });
        setBaselineJson(payloadJson);
      }
      await fn();
      toast({ variant: 'success', title: successTitle });
    } catch (err) {
      toast({ variant: 'danger', title: 'Action failed', description: getErrorMessage(err) });
    }
  }

  async function handleTestAiNode() {
    if (
      !selectedNode ||
      (selectedNode.type !== 'classify' &&
        selectedNode.type !== 'extract' &&
        selectedNode.type !== 'agent')
    ) {
      return;
    }
    setAiTestResult(null);
    try {
      const res = await testAi.mutateAsync({
        task: selectedNode.type,
        input: aiSampleInput,
        prompt: selectedNode.prompt,
        labels: selectedNode.labels,
        ...(selectedNode.type === 'extract' && { output_schema: selectedNode.output_schema }),
        confidence_threshold: selectedNode.confidence_threshold ?? 0,
        provider: selectedNode.provider ?? 'auto',
        model: selectedNode.model,
      });
      setAiTestResult(res);
    } catch (err) {
      toast({ variant: 'danger', title: 'AI test failed', description: getErrorMessage(err) });
    }
  }

  async function handleGenerateCopilot() {
    const cleanPrompt = copilotPrompt.trim();
    if (cleanPrompt.length < 8) {
      setCopilotError('Please describe what you want the workflow to do (at least 8 characters).');
      return;
    }
    setCopilotError(null);
    try {
      const res = await generateCopilot.mutateAsync({
        prompt: cleanPrompt,
        current_definition:
          definitionNodes.length > 0
            ? { trigger, nodes: definitionNodes, edges: definitionEdges }
            : null,
      });
      setTrigger(res.definition.trigger ?? { type: 'manual' });
      setNodes(toFlowNodes(res.definition.nodes ?? []));
      setEdges(toFlowEdges(res.definition.edges ?? []));
      setSelectedNodeId(null);
      setInspectorMode('trigger');
      setCopilotOpen(false);
      setTimeout(() => {
        void rfInstanceRef.current?.fitView({ padding: 0.2 });
      }, 60);
      toast({
        variant: 'success',
        title: 'Workflow generated by AI Copilot',
        description: `${res.summary} (${res.provider} / ${res.model}) — review nodes and click Save Draft.`,
      });
    } catch (err) {
      setCopilotError(getErrorMessage(err));
    }
  }

  if (wfQuery.isLoading || dashQuery.isLoading) {
    return (
      <div className="space-y-4 p-4 sm:p-6">
        <Skeleton className="h-14 w-full" />
        <Skeleton className="h-[72vh] w-full" />
      </div>
    );
  }

  if (wfQuery.isError || !wf) {
    return (
      <div className="p-4 sm:p-6">
        <ErrorState
          title="Could not load workflow"
          message={getErrorMessage(wfQuery.error)}
          onRetry={() => void wfQuery.refetch()}
        />
      </div>
    );
  }

  const totalValidationErrors = Object.values(nodeValidationErrors).flat().length;
  const previousNodeIds = definitionNodes.filter((n) => n.id !== selectedNodeId).map((n) => n.id);

  const inspectorContent = (
    <>
      {inspectorMode === 'trigger' || !selectedNode ? (
        <div className="space-y-4">
          <div className="flex items-center justify-between border-b border-[var(--border)] pb-3">
            <div>
              <h2 className="text-sm font-semibold text-[var(--text)]">Start of workflow</h2>
              <p className="mt-0.5 text-[13px] text-[var(--text-muted)]">What makes it run</p>
            </div>
            <button
              type="button"
              onClick={() => setMobileInspectorOpen(false)}
              className="rounded p-1 text-[var(--text-muted)] hover:bg-[var(--surface-muted)] lg:hidden cursor-pointer"
              aria-label="Close inspector"
            >
              <X className="h-4 w-4" />
            </button>
          </div>

          <Select
            label="Trigger type"
            disabled={!isCanvasEditable}
            value={trigger.type}
            onChange={(e) => {
              const t = e.target.value as DeptTriggerConfig['type'];
              if (t === 'schedule') {
                setTrigger({ type: 'schedule', mode: 'daily', time: '09:00' });
              } else if (t === 'event') {
                setTrigger({
                  type: 'event',
                  source: availableEventSources[0]?.value ?? 'gmail.new_email',
                });
              } else {
                setTrigger({ type: 'manual' });
              }
            }}
          >
            <option value="schedule">Schedule</option>
            <option value="event">Event</option>
            <option value="manual">Manual</option>
          </Select>

          {trigger.type === 'schedule' && (
            <ScheduleEditor
              value={trigger}
              timezone={deptTimezone}
              disabled={!isCanvasEditable}
              onChange={setTrigger}
            />
          )}

          {trigger.type === 'event' && (
            <Select
              label="Event source"
              disabled={!isCanvasEditable}
              value={trigger.source}
              onChange={(e) => setTrigger({ type: 'event', source: e.target.value })}
            >
              {availableEventSources.map((src) => (
                <option key={src.value} value={src.value}>
                  {src.label}
                </option>
              ))}
            </Select>
          )}
          {trigger.type === 'event' && availableEventSources.length === 0 && (
            <Alert kind="warning">
              No connected account in this department can start a workflow. Connect Gmail or Slack
              first.
            </Alert>
          )}

          {trigger.type === 'manual' && (
            <div className="rounded-[var(--radius-lg)] bg-[var(--surface-muted)] p-3 text-[13px] leading-relaxed text-[var(--text-muted)]">
              Runs when a builder or admin chooses <strong>Run Now</strong>.
            </div>
          )}

          {canReview && wf.status === 'in_review' && (
            <div className="border-t border-[var(--border)] pt-3">
              <Input
                label="Reviewer comment"
                value={reviewComment}
                onChange={(e) => setReviewComment(e.target.value)}
                placeholder="Optional"
              />
            </div>
          )}
        </div>
      ) : (
        <div className="space-y-4">
          <div className="flex items-center justify-between border-b border-[var(--border)] pb-3">
            <div className="min-w-0">
              <h2 className="text-sm font-semibold text-[var(--text)]">
                {stepMeta(selectedNode.type)?.label ?? selectedNode.type}
              </h2>
              <p className="mt-0.5 truncate font-mono text-xs text-[var(--text-subtle)]">
                {selectedNode.id}
              </p>
            </div>
            <div className="flex items-center gap-1">
              {isCanvasEditable && (
                <Button
                  type="button"
                  variant="ghost"
                  size="sm"
                  className="px-2 hover:text-[var(--danger)]"
                  aria-label="Remove node"
                  onClick={() => {
                    setNodes((nds) => nds.filter((n) => n.id !== selectedNode.id));
                    setEdges((eds) =>
                      eds.filter(
                        (e) => e.source !== selectedNode.id && e.target !== selectedNode.id,
                      ),
                    );
                    setSelectedNodeId(null);
                    setInspectorMode('trigger');
                  }}
                >
                  <Trash2 className="h-4 w-4" />
                </Button>
              )}
              <button
                type="button"
                onClick={() => setMobileInspectorOpen(false)}
                className="rounded p-1 text-[var(--text-muted)] hover:bg-[var(--surface-muted)] lg:hidden cursor-pointer"
                aria-label="Close inspector"
              >
                <X className="h-4 w-4" />
              </button>
            </div>
          </div>

          {(nodeValidationErrors[selectedNode.id] ?? []).map((err, i) => (
            <Alert key={i} kind="error">
              {err}
            </Alert>
          ))}

          <Input
            label="Label"
            disabled={!isCanvasEditable}
            value={selectedNode.label ?? ''}
            onChange={(e) => patchSelectedNode({ label: e.target.value })}
          />

          {(selectedNode.type === 'classify' ||
            selectedNode.type === 'extract' ||
            selectedNode.type === 'agent') && (
            <div className="space-y-3">
              <Textarea
                label="Prompt"
                rows={4}
                disabled={!isCanvasEditable}
                value={selectedNode.prompt ?? ''}
                onChange={(e) => patchSelectedNode({ prompt: e.target.value })}
              />
              {selectedNode.type === 'classify' && (
                <LabelsField
                  key={`${selectedNode.id}:${hydrateTick}`}
                  value={selectedNode.labels}
                  disabled={!isCanvasEditable}
                  onChange={(labels) => patchSelectedNode({ labels })}
                />
              )}
              {selectedNode.type === 'extract' && (
                <SchemaField
                  key={`${selectedNode.id}:${hydrateTick}`}
                  value={selectedNode.output_schema}
                  disabled={!isCanvasEditable}
                  onChange={(output_schema) => patchSelectedNode({ output_schema })}
                />
              )}
              {selectedNode.type === 'agent' && (
                <Textarea
                  label="System prompt (optional)"
                  rows={3}
                  hint="Used only when Prompt is empty."
                  disabled={!isCanvasEditable}
                  value={selectedNode.system_prompt ?? ''}
                  onChange={(e) => patchSelectedNode({ system_prompt: e.target.value || null })}
                />
              )}
              {selectedNode.type === 'agent' && (
                <label className="flex items-center gap-2 text-[13px] text-[var(--text)] cursor-pointer">
                  <input
                    type="checkbox"
                    disabled={!isCanvasEditable}
                    checked={Boolean(selectedNode.require_sources)}
                    onChange={(e) => patchSelectedNode({ require_sources: e.target.checked })}
                  />
                  Require Knowledge Hub sources
                </label>
              )}
              <Input
                label="Confidence threshold (0 to 1)"
                type="number"
                step="0.05"
                min={0}
                max={1}
                disabled={!isCanvasEditable}
                value={selectedNode.confidence_threshold ?? 0}
                onChange={(e) =>
                  patchSelectedNode({ confidence_threshold: Number(e.target.value) })
                }
              />
              <Select
                label="Provider"
                disabled={!isCanvasEditable}
                value={selectedNode.provider ?? 'auto'}
                onChange={(e) =>
                  patchSelectedNode({
                    provider: e.target.value as DeptWorkflowNode['provider'],
                  })
                }
              >
                <option value="auto">Auto (Groq, then Gemini)</option>
                <option value="groq">Groq</option>
                <option value="gemini">Gemini</option>
              </Select>
              <Input
                label="Model override (optional)"
                disabled={!isCanvasEditable}
                value={selectedNode.model ?? ''}
                onChange={(e) => patchSelectedNode({ model: e.target.value || null })}
              />

              {canEdit && (
                <div className="space-y-2 border-t border-[var(--border)] pt-3">
                  <Textarea
                    label="Sample input"
                    rows={3}
                    value={aiSampleInput}
                    onChange={(e) => setAiSampleInput(e.target.value)}
                  />
                  <Button
                    type="button"
                    variant="secondary"
                    size="sm"
                    className="w-full"
                    loading={testAi.isPending}
                    onClick={() => void handleTestAiNode()}
                  >
                    <Sparkles className="h-3.5 w-3.5" />
                    Test {selectedNode.type} node
                  </Button>
                  {aiTestResult && (
                    <div className="space-y-2 rounded-[var(--radius-lg)] bg-[var(--surface-muted)] p-3 text-xs">
                      <div className="flex items-center justify-between">
                        <Badge variant="primary">{aiTestResult.provider}</Badge>
                        <span className="font-mono text-[var(--text-muted)]">
                          {aiTestResult.latency_ms}ms
                        </span>
                      </div>
                      <pre className="overflow-x-auto font-mono text-[11px] text-[var(--text)]">
                        {JSON.stringify(aiTestResult.output, null, 2)}
                      </pre>
                    </div>
                  )}
                </div>
              )}
            </div>
          )}

          {selectedNode.type === 'retrieve' && (
            <div className="space-y-3">
              <Select
                label="Search in"
                disabled={!isCanvasEditable}
                value={selectedNode.mode ?? 'knowledge'}
                onChange={(e) =>
                  patchSelectedNode({ mode: e.target.value as 'knowledge' | 'aggregate_ops' })
                }
              >
                <option value="knowledge">Knowledge Hub</option>
                <option value="aggregate_ops">Operations metrics (weekly report)</option>
              </Select>
              <Input
                label="Query"
                disabled={!isCanvasEditable}
                value={selectedNode.query_template ?? ''}
                placeholder="{{trigger.text}}"
                onChange={(e) => patchSelectedNode({ query_template: e.target.value })}
              />
              <Input
                label="Results to return"
                type="number"
                min={1}
                max={20}
                disabled={!isCanvasEditable}
                value={selectedNode.top_k ?? 5}
                onChange={(e) => patchSelectedNode({ top_k: Number(e.target.value) })}
              />
              <label className="flex items-center gap-2 text-[13px] text-[var(--text)] cursor-pointer">
                <input
                  type="checkbox"
                  disabled={!isCanvasEditable}
                  checked={selectedNode.include_company_shared ?? true}
                  onChange={(e) => patchSelectedNode({ include_company_shared: e.target.checked })}
                />
                Include documents shared with all departments
              </label>
            </div>
          )}

          {selectedNode.type === 'wait' && (
            <div className="space-y-3">
              <Input
                label="Wait (seconds)"
                type="number"
                min={1}
                max={86400}
                disabled={!isCanvasEditable}
                value={selectedNode.wait_seconds ?? 60}
                onChange={(e) => patchSelectedNode({ wait_seconds: Number(e.target.value) })}
              />
              <Input
                label="Until expression (optional)"
                disabled={!isCanvasEditable}
                value={selectedNode.until_expression ?? ''}
                placeholder="trigger.ready == true"
                onChange={(e) => patchSelectedNode({ until_expression: e.target.value || null })}
              />
            </div>
          )}

          {selectedNode.type === 'condition' && (
            <Input
              label="Expression"
              disabled={!isCanvasEditable}
              value={selectedNode.expression ?? ''}
              placeholder="ai_1.score >= 70"
              onChange={(e) => patchSelectedNode({ expression: e.target.value })}
            />
          )}

          {selectedNode.type === 'approval' && (
            <div className="space-y-3">
              <Select
                label="Who can approve"
                disabled={!isCanvasEditable}
                value={selectedNode.role ?? 'reviewer'}
                onChange={(e) =>
                  patchSelectedNode({ role: e.target.value as 'reviewer' | 'admin' })
                }
              >
                <option value="reviewer">Reviewer</option>
                <option value="admin">Admin</option>
              </Select>
              <Input
                label="Timeout in hours (1 to 720, optional)"
                type="number"
                min={1}
                max={720}
                disabled={!isCanvasEditable}
                value={selectedNode.timeout_hours ?? ''}
                onChange={(e) =>
                  patchSelectedNode({
                    timeout_hours: e.target.value ? Number(e.target.value) : null,
                  })
                }
              />
            </div>
          )}

          {selectedNode.type === 'action' && (
            <div className="space-y-3">
              <Select
                label="Action"
                disabled={!isCanvasEditable}
                value={selectedNode.action ?? ''}
                onChange={(e) =>
                  patchSelectedNode({
                    action: e.target.value,
                    params: paramsForAction(
                      selectedNode.params ?? {},
                      selectedNode.action,
                      e.target.value,
                    ),
                  })
                }
              >
                {!availableActions.some((act) => act.value === selectedNode.action) && (
                  <option value={selectedNode.action ?? ''}>
                    {selectedNode.action
                      ? `${selectedNode.action} (not connected)`
                      : 'No connected action providers'}
                  </option>
                )}
                {availableActions.map((act) => (
                  <option key={act.value} value={act.value}>
                    {act.label}
                  </option>
                ))}
              </Select>
              <ActionParamFields
                key={`${selectedNode.id}:${selectedNode.action ?? ''}`}
                action={selectedNode.action}
                params={selectedNode.params ?? {}}
                disabled={!isCanvasEditable}
                previousNodeIds={previousNodeIds}
                departmentId={deptId}
                onChange={(params) => patchSelectedNode({ params })}
              />
            </div>
          )}
        </div>
      )}
    </>
  );

  return (
    <div className="flex h-[calc(100vh-3.5rem)] flex-col overflow-hidden bg-[var(--bg)]">
      <header className="flex flex-wrap items-center justify-between gap-2 border-b border-[var(--border)] bg-[var(--surface)] px-3 py-2 sm:px-4">
        <div className="flex min-w-0 items-center gap-2.5">
          <Button
            type="button"
            variant="ghost"
            size="sm"
            aria-label="Back to department"
            onClick={() => navigate(`/departments/${deptId}`)}
          >
            <ArrowLeft className="h-4 w-4" />
          </Button>
          <div className="min-w-0">
            <div className="flex flex-wrap items-center gap-2">
              <h1 className="truncate text-sm font-semibold text-[var(--text)] sm:text-[15px]">
                {wf.name}
              </h1>
              <Badge variant={STATUS_BADGE[wf.status] ?? 'neutral'}>
                <StatusDot tone={STATUS_BADGE[wf.status] ?? 'neutral'} />
                {statusLabel(wf.status)}
              </Badge>
              <span className="text-xs tabular-nums text-[var(--text-subtle)]">
                v{wf.version}
                {wf.active_version ? `, live v${wf.active_version}` : ''}
              </span>
              {isDirty && (
                <span className="inline-flex items-center gap-1.5 text-xs text-[var(--text-muted)]">
                  <StatusDot tone="warning" />
                  Unsaved changes
                </span>
              )}
            </div>
            {wf.review_comment && (
              <p className="mt-0.5 truncate text-xs text-[var(--warning)]">
                Review note: {wf.review_comment}
              </p>
            )}
          </div>
        </div>

        <div className="flex flex-wrap items-center gap-1.5 sm:gap-2">
          {canEdit && wf.status !== 'in_review' && (
            <Button
              type="button"
              variant="secondary"
              size="sm"
              className="md:hidden"
              onClick={() => setMobilePaletteOpen(true)}
            >
              <Layers className="h-3.5 w-3.5" />
              Steps
            </Button>
          )}
          <Button
            type="button"
            variant="secondary"
            size="sm"
            className="lg:hidden"
            onClick={() => setMobileInspectorOpen(true)}
          >
            <SlidersHorizontal className="h-3.5 w-3.5" />
            Inspector
          </Button>

          {isCanvasEditable && (
            <Button
              type="button"
              variant="secondary"
              size="sm"
              onClick={() => {
                setCopilotError(null);
                setCopilotOpen(true);
              }}
            >
              <Sparkles className="h-3.5 w-3.5 text-[var(--primary)]" />
              AI Copilot
            </Button>
          )}
          <Button
            type="button"
            variant="ghost"
            size="sm"
            onClick={() => {
              setInspectorMode('trigger');
              setSelectedNodeId(null);
              setMobileInspectorOpen(true);
            }}
          >
            <Zap className="h-3.5 w-3.5" />
            Trigger
          </Button>
          <Button type="button" variant="ghost" size="sm" onClick={() => setRunsOpen(true)}>
            <History className="h-3.5 w-3.5" />
            Runs ({runsQuery.data?.length ?? 0})
          </Button>
          <Button type="button" variant="ghost" size="sm" onClick={() => setVersionsOpen(true)}>
            <Layers className="h-3.5 w-3.5" />
            Versions
          </Button>

          {canEdit && wf.status !== 'in_review' && (
            <Button
              type="button"
              variant="secondary"
              size="sm"
              loading={updateWf.isPending}
              onClick={() => void handleSave()}
            >
              <Save className="h-3.5 w-3.5" />
              Save Draft
            </Button>
          )}

          {canEdit && (wf.status === 'draft' || wf.status === 'paused') && (
            <Button
              type="button"
              size="sm"
              loading={lifecycle.submitReview.isPending}
              onClick={() =>
                void handleLifecycle(
                  () => lifecycle.submitReview.mutateAsync(),
                  'Submitted for review',
                  true,
                )
              }
            >
              <Send className="h-3.5 w-3.5" />
              Submit for Review
            </Button>
          )}

          {canReview && wf.status === 'in_review' && (
            <>
              <Button
                type="button"
                variant="secondary"
                size="sm"
                loading={lifecycle.decideReview.isPending}
                onClick={() =>
                  void handleLifecycle(
                    () =>
                      lifecycle.decideReview.mutateAsync({
                        decision: 'send_back',
                        comment: reviewComment.trim() || 'Changes requested',
                      }),
                    'Sent back to draft',
                  )
                }
              >
                Send Back
              </Button>
              <Button
                type="button"
                variant="secondary"
                size="sm"
                loading={lifecycle.decideReview.isPending}
                onClick={() =>
                  void handleLifecycle(
                    () =>
                      lifecycle.decideReview.mutateAsync({
                        decision: 'approve',
                        comment: reviewComment.trim() || 'Approved',
                      }),
                    'Review approved',
                  )
                }
              >
                <CheckCircle2 className="h-3.5 w-3.5 text-[var(--success)]" />
                Approve Review
              </Button>
            </>
          )}

          {canAdmin && wf.status === 'in_review' && (
            <>
              <Button
                type="button"
                variant="secondary"
                size="sm"
                loading={evalWf.isPending}
                onClick={() =>
                  void handleLifecycle(async () => {
                    const res = await evalWf.mutateAsync();
                    setPreflightResult(res);
                    if (!res.passed) {
                      throw new Error(
                        `Preflight score ${res.score.toFixed(2)} below threshold ${res.pass_threshold.toFixed(2)}`,
                      );
                    }
                    return res;
                  }, 'Preflight check passed')
                }
              >
                <FlaskConical className="h-3.5 w-3.5" />
                Preflight Check
              </Button>
              <Button
                type="button"
                size="sm"
                loading={lifecycle.activate.isPending}
                onClick={() =>
                  void handleLifecycle(() => lifecycle.activate.mutateAsync(), 'Workflow activated', true)
                }
              >
                Activate
              </Button>
            </>
          )}

          {canAdmin && wf.status === 'active' && (
            <Button
              type="button"
              variant="secondary"
              size="sm"
              loading={lifecycle.pause.isPending}
              onClick={() =>
                void handleLifecycle(() => lifecycle.pause.mutateAsync(), 'Workflow paused')
              }
            >
              <Pause className="h-3.5 w-3.5" />
              Pause
            </Button>
          )}

          {canAdmin && wf.status === 'paused' && (
            <Button
              type="button"
              size="sm"
              loading={lifecycle.resume.isPending}
              onClick={() =>
                void handleLifecycle(() => lifecycle.resume.mutateAsync(), 'Workflow resumed', true)
              }
            >
              <Play className="h-3.5 w-3.5" />
              Resume
            </Button>
          )}

          {canEdit && wf.status === 'active' && (
            <Button
              type="button"
              size="sm"
              loading={lifecycle.runNow.isPending}
              onClick={() => setRunNowOpen(true)}
            >
              <Play className="h-3.5 w-3.5" />
              Run Now
            </Button>
          )}
        </div>
      </header>

      {totalValidationErrors > 0 && (
        <div className="border-b border-[var(--border)] bg-[var(--warning-soft)]">
          <button
            type="button"
            aria-expanded={issuesOpen}
            onClick={() => setIssuesOpen((open) => !open)}
            className="flex w-full cursor-pointer items-center gap-2 px-4 py-2 text-left text-[13px] text-[var(--text)]"
          >
            <AlertTriangle className="h-4 w-4 shrink-0 text-[var(--warning)]" />
            <span className="flex-1">
              {totalValidationErrors} {totalValidationErrors === 1 ? 'issue' : 'issues'} to fix before
              activating
            </span>
            <ChevronDown
              className={`h-4 w-4 text-[var(--text-muted)] transition-transform ${issuesOpen ? 'rotate-180' : ''}`}
            />
          </button>
          {issuesOpen && (
            <ul className="max-h-40 overflow-y-auto px-2 pb-2">
              {definitionNodes.flatMap((n) =>
                (nodeValidationErrors[n.id] ?? []).map((issue) => (
                  <li key={`${n.id}:${issue}`}>
                    <button
                      type="button"
                      onClick={() => inspectNode(n.id)}
                      className="w-full cursor-pointer rounded-[var(--radius-md)] px-2 py-1.5 text-left text-[13px] hover:bg-[var(--surface)]"
                    >
                      <span className="font-medium text-[var(--text)]">{n.label}</span>{' '}
                      <span className="text-[var(--text-muted)]">{issue}</span>
                    </button>
                  </li>
                )),
              )}
            </ul>
          )}
        </div>
      )}

      <div className="relative flex flex-1 min-h-0 overflow-hidden">
        {canEdit && wf.status !== 'in_review' && (
          <>
            <aside className="hidden w-60 shrink-0 overflow-y-auto border-r border-[var(--border)] bg-[var(--surface)] p-3 md:block">
              <p className="mb-4 px-2 text-[13px] text-[var(--text-muted)]">
                Drag a step onto the canvas, or click to add it.
              </p>
              <StepPalette draggable onAdd={(type) => addNode(type)} />
            </aside>

            {mobilePaletteOpen && (
              <div className="fixed inset-0 z-40 md:hidden">
                <div
                  className="fixed inset-0 bg-black/45"
                  onClick={() => setMobilePaletteOpen(false)}
                />
                <div className="fixed inset-y-0 left-0 z-50 w-72 border-r border-[var(--border)] bg-[var(--surface)] p-4 shadow-[var(--shadow-lg)] overflow-y-auto">
                  <div className="mb-4 flex items-center justify-between px-2">
                    <h2 className="text-sm font-semibold text-[var(--text)]">Add a step</h2>
                    <button
                      type="button"
                      aria-label="Close steps"
                      onClick={() => setMobilePaletteOpen(false)}
                      className="cursor-pointer rounded p-1 text-[var(--text-muted)]"
                    >
                      <X className="h-4 w-4" />
                    </button>
                  </div>
                  <StepPalette onAdd={(type) => addNode(type)} />
                </div>
              </div>
            )}
          </>
        )}

        <div
          className="relative flex-1 min-w-0 bg-[var(--canvas-bg)]"
          onDragOver={onDragOver}
          onDrop={onDrop}
        >
          {nodes.length === 0 && (
            <div className="pointer-events-none absolute inset-0 z-10 flex items-center justify-center p-6">
              <div className="max-w-xs text-center">
                <Workflow className="mx-auto h-6 w-6 text-[var(--text-subtle)]" />
                <p className="mt-3 text-sm font-semibold text-[var(--text)]">Add the first step</p>
                <p className="mt-1 text-[13px] text-[var(--text-muted)]">
                  {isCanvasEditable
                    ? 'Choose a step from the list to start building this workflow.'
                    : 'This workflow has no steps yet.'}
                </p>
              </div>
            </div>
          )}

          {selectedRunId && runSteps && (
            <div className="absolute left-3 top-3 z-10 flex items-center gap-2 rounded-[var(--radius-lg)] border border-[var(--border)] bg-[var(--surface-elevated)] py-1 pl-3 pr-1 text-[13px] text-[var(--text-muted)] shadow-[var(--shadow-sm)]">
              <StatusDot tone={runTone(runDetailQuery.data?.status ?? '')} />
              Showing run {selectedRunId.slice(0, 8)}
              <Button type="button" variant="ghost" size="sm" onClick={() => setSelectedRunId(null)}>
                Clear
              </Button>
            </div>
          )}

          <ReactFlow
            nodes={displayNodes}
            edges={edges}
            onInit={(instance) => {
              rfInstanceRef.current = instance;
              instance.fitView({ padding: 0.25 });
            }}
            onNodesChange={isCanvasEditable ? onNodesChange : undefined}
            onEdgesChange={isCanvasEditable ? onEdgesChange : undefined}
            onConnect={isCanvasEditable ? onConnect : undefined}
            nodesDraggable={isCanvasEditable}
            nodesConnectable={isCanvasEditable}
            connectionLineType={ConnectionLineType.SmoothStep}
            nodeTypes={NODE_TYPES}
            onNodeClick={(_, n) => {
              setSelectedNodeId(n.id);
              setInspectorMode('node');
              setAiTestResult(null);
              setMobileInspectorOpen(true);
            }}
            minZoom={0.2}
            colorMode={theme}
            fitView
          >
            <Background
              variant={BackgroundVariant.Lines}
              gap={24}
              lineWidth={1}
              color="var(--paper-line-strong)"
            />
            <Controls />
            <MiniMap
              className="!hidden xl:!block"
              nodeColor="var(--border-hover)"
              nodeStrokeColor="var(--signal)"
              maskColor="color-mix(in srgb, var(--canvas-bg) 75%, transparent)"
            />
          </ReactFlow>
        </div>

        <aside className="hidden w-80 xl:w-96 shrink-0 overflow-y-auto border-l border-[var(--border)] bg-[var(--surface)] p-4 lg:block">
          {inspectorContent}
        </aside>

        {mobileInspectorOpen && (
          <div className="fixed inset-0 z-40 lg:hidden">
            <div
              className="fixed inset-0 bg-black/45"
              onClick={() => setMobileInspectorOpen(false)}
            />
            <div className="fixed inset-y-0 right-0 z-50 w-[min(22rem,92vw)] overflow-y-auto border-l border-[var(--border)] bg-[var(--surface)] p-4 shadow-[var(--shadow-lg)]">
              {inspectorContent}
            </div>
          </div>
        )}
      </div>

      <Dialog
        open={runNowOpen}
        onOpenChange={setRunNowOpen}
        title="Run this workflow"
        description="These values stand in for the incoming message. Any connected actions will really run."
      >
        <div className="space-y-4">
          {!isMarketingDept && (
            <Input
              label="Sender email"
              hint="{{trigger.from_email}}, used for replies"
              type="email"
              value={runNowRecipient}
              onChange={(e) => setRunNowRecipient(e.target.value)}
              placeholder="name@company.com"
            />
          )}
          <Input
            label={isMarketingDept ? 'Post topic' : 'Subject or question'}
            hint={isMarketingDept ? '{{trigger.topic}}, {{trigger.subject}}' : '{{trigger.subject}}, {{trigger.question}}'}
            value={effectiveRunNowSubject}
            onChange={(e) => setRunNowSubject(e.target.value)}
            placeholder={isMarketingDept ? 'New product launch or weekly tip' : 'Duplicate invoice refund request'}
          />
          <Textarea
            label={isMarketingDept ? 'Post brief & key points' : 'Message'}
            hint="{{trigger.body}}"
            rows={4}
            value={effectiveRunNowBody}
            onChange={(e) => setRunNowBody(e.target.value)}
            placeholder={
              isMarketingDept
                ? 'Key highlights or call-to-action for LinkedIn, Facebook, and Instagram'
                : 'Customer email or policy question'
            }
          />
          {isMarketingDept && (
            <label className="flex cursor-pointer items-center gap-2 text-xs text-[var(--text-muted)]">
              <input
                type="checkbox"
                checked={runNowForceRepublish}
                onChange={(e) => setRunNowForceRepublish(e.target.checked)}
                className="h-3.5 w-3.5 rounded border-[var(--border)] accent-[var(--primary)]"
              />
              Force republish (allow re-posting an already-published or expired-claim video)
            </label>
          )}
          <div className="flex justify-end gap-2 pt-2">
            <Button type="button" variant="secondary" onClick={() => setRunNowOpen(false)}>
              Cancel
            </Button>
            <Button
              type="button"
              loading={lifecycle.runNow.isPending}
              onClick={() =>
                void handleLifecycle(async () => {
                  const res = await lifecycle.runNow.mutateAsync({
                    from_email: !isMarketingDept ? runNowRecipient.trim() || undefined : undefined,
                    to_email: !isMarketingDept ? runNowRecipient.trim() || undefined : undefined,
                    subject: effectiveRunNowSubject.trim(),
                    topic: isMarketingDept ? effectiveRunNowSubject.trim() : undefined,
                    body: effectiveRunNowBody.trim(),
                    question: `${effectiveRunNowSubject.trim()} ${effectiveRunNowBody.trim()}`.trim(),
                    text: `${effectiveRunNowSubject.trim()} ${effectiveRunNowBody.trim()}`.trim(),
                    force_republish: isMarketingDept && runNowForceRepublish ? true : undefined,
                  });
                  setRunNowOpen(false);
                  setSelectedRunId(res.id);
                  setRunsOpen(true);
                  return res;
                }, 'Workflow run executed')
              }
            >
              <Play className="h-3.5 w-3.5" />
              Run workflow
            </Button>
          </div>
        </div>
      </Dialog>

      <Dialog
        open={runsOpen}
        onOpenChange={setRunsOpen}
        title="Runs"
        description="Each step with its result. Sensitive values are redacted."
        maxWidth="max-w-4xl"
      >
        {runsQuery.isLoading ? (
          <Skeleton className="h-48 w-full" />
        ) : runsQuery.isError ? (
          <Alert kind="error">{getErrorMessage(runsQuery.error)}</Alert>
        ) : (runsQuery.data ?? []).length === 0 ? (
          <PanelEmpty icon={History} title="No runs yet">
            Runs appear here once the workflow is active.
          </PanelEmpty>
        ) : (
          <div className="grid gap-5 md:grid-cols-[15rem_minmax(0,1fr)]">
            <ul className="max-h-56 space-y-0.5 overflow-y-auto md:max-h-[55vh]">
              {(runsQuery.data ?? []).map((r) => (
                <li key={r.id}>
                  <button
                    type="button"
                    aria-current={selectedRunId === r.id}
                    onClick={() => setSelectedRunId(r.id)}
                    className={`flex w-full cursor-pointer items-center gap-2.5 rounded-[var(--radius-lg)] px-3 py-2 text-left ${
                      selectedRunId === r.id
                        ? 'bg-[var(--primary-soft)]'
                        : 'hover:bg-[var(--surface-muted)]'
                    }`}
                  >
                    <StatusDot tone={runTone(r.status)} pulse={r.status === 'running'} />
                    <span className="min-w-0 flex-1">
                      <span className="block text-[13px] font-medium text-[var(--text)]">
                        {statusLabel(r.status)}
                      </span>
                      <span className="block truncate text-xs text-[var(--text-muted)]">
                        {[statusLabel(r.trigger_type), timeAgo(r.started_at)]
                          .filter(Boolean)
                          .join(' · ')}
                      </span>
                    </span>
                    <span className="font-mono text-[11px] text-[var(--text-subtle)]">
                      {r.id.slice(0, 8)}
                    </span>
                  </button>
                </li>
              ))}
            </ul>

            <div className="min-w-0">
              {!selectedRunId && (
                <PanelEmpty icon={History} title="Select a run">
                  Its steps will also be marked on the canvas.
                </PanelEmpty>
              )}
              {selectedRunId && runDetailQuery.isLoading && <Skeleton className="h-32 w-full" />}
              {selectedRunId && runDetailQuery.isError && (
                <Alert kind="error">{getErrorMessage(runDetailQuery.error)}</Alert>
              )}
              {selectedRunId && runDetailQuery.data && (
                <>
                  <div className="mb-3 flex items-center justify-between gap-2">
                    <h3 className="text-sm font-semibold text-[var(--text)]">
                      Steps{' '}
                      <span className="font-normal text-[var(--text-subtle)]">
                        {runDetailQuery.data.steps.length}
                      </span>
                    </h3>
                    {canAdmin && (
                      <Button
                        type="button"
                        variant="secondary"
                        size="sm"
                        loading={replayRun.isPending}
                        onClick={() =>
                          void handleLifecycle(async () => {
                            const replayed = await replayRun.mutateAsync(selectedRunId);
                            setSelectedRunId(replayed.id);
                            return replayed;
                          }, 'Run replayed')
                        }
                      >
                        <RotateCcw className="h-3.5 w-3.5" />
                        Replay
                      </Button>
                    )}
                  </div>
                  {runDetailQuery.data.error && (
                    <div className="mb-3">
                      <Alert kind="error">{runDetailQuery.data.error}</Alert>
                    </div>
                  )}
                  <ol className="divide-y divide-[var(--border)] rounded-[var(--radius-lg)] border border-[var(--border)]">
                    {runDetailQuery.data.steps.map((s) => (
                      <li key={s.id} className="px-4 py-3">
                        <div className="flex items-center gap-2 text-[13px]">
                          <StatusDot tone={runTone(s.status)} pulse={s.status === 'running'} />
                          <span className="min-w-0 truncate font-medium text-[var(--text)]">
                            {s.node_id}
                          </span>
                          <span className="text-[var(--text-subtle)]">
                            {stepMeta(s.node_type)?.label ?? s.node_type}
                          </span>
                          <span className="ml-auto shrink-0 tabular-nums text-[var(--text-muted)]">
                            {[statusLabel(s.status), formatDuration(s.started_at, s.finished_at)]
                              .filter(Boolean)
                              .join(' · ')}
                          </span>
                        </div>
                        {s.error && (
                          <p className="mt-2 text-[13px] text-[var(--danger)]">{s.error}</p>
                        )}
                        {s.output && (
                          <details className="mt-2">
                            <summary className="cursor-pointer text-xs text-[var(--text-muted)] hover:text-[var(--text)]">
                              Output
                            </summary>
                            <pre className="mt-2 max-h-64 overflow-auto rounded-[var(--radius-md)] bg-[var(--surface-muted)] p-3 font-mono text-xs text-[var(--text)]">
                              {JSON.stringify(s.output, null, 2)}
                            </pre>
                          </details>
                        )}
                      </li>
                    ))}
                  </ol>
                </>
              )}
            </div>
          </div>
        )}
      </Dialog>

      <Dialog
        open={versionsOpen}
        onOpenChange={setVersionsOpen}
        title="Versions"
        description="Restore an earlier version as a new draft."
        maxWidth="max-w-xl"
      >
        <div className="space-y-3">
          {versionsQuery.isLoading ? (
            <Skeleton className="h-24 w-full" />
          ) : versionsQuery.isError ? (
            <Alert kind="error">{getErrorMessage(versionsQuery.error)}</Alert>
          ) : (versionsQuery.data ?? []).length === 0 ? (
            <PanelEmpty icon={Layers} title="No versions yet" />
          ) : (
            <div className="divide-y divide-[var(--border)]">
              {(versionsQuery.data ?? []).map((v) => (
                <div
                  key={v.id}
                  className="flex items-center justify-between gap-3 py-3 text-[13px]"
                >
                  <div className="space-y-0.5">
                    <div className="flex items-center gap-2">
                      <span className="font-semibold text-[var(--text)]">v{v.version_number}</span>
                      <Badge variant={v.status === 'active' ? 'success' : 'neutral'}>
                        {statusLabel(v.status)}
                      </Badge>
                    </div>
                    {v.created_at && (
                      <p className="text-xs text-[var(--text-subtle)]">
                        {new Date(v.created_at).toLocaleString()}
                      </p>
                    )}
                    {v.change_note && (
                      <p className="text-[var(--text-muted)]">{v.change_note}</p>
                    )}
                  </div>
                  {canEdit && (
                    <Button
                      type="button"
                      size="sm"
                      variant="secondary"
                      loading={restoreVersion.isPending}
                      onClick={() =>
                        void handleLifecycle(async () => {
                          await restoreVersion.mutateAsync(v.id);
                          setVersionsOpen(false);
                        }, `Restored v${v.version_number} as draft`)
                      }
                    >
                      <RotateCcw className="h-3.5 w-3.5" />
                      Restore as draft
                    </Button>
                  )}
                </div>
              ))}
            </div>
          )}
        </div>
      </Dialog>

      <Dialog
        open={Boolean(preflightResult)}
        onOpenChange={(open) => {
          if (!open) setPreflightResult(null);
        }}
        title="Preflight check"
        description={
          preflightResult
            ? `Score ${(preflightResult.score * 100).toFixed(0)}% (threshold ${(preflightResult.pass_threshold * 100).toFixed(0)}%)`
            : undefined
        }
      >
        {preflightResult && (
          <div className="space-y-2.5">
            <Alert kind={preflightResult.passed ? 'success' : 'error'}>
              {preflightResult.passed
                ? 'All preflight checks passed. Ready to activate.'
                : 'Preflight check failed. Resolve highlighted items before activating.'}
            </Alert>
            {(preflightResult.checks ?? []).map((chk) => (
              <div
                key={chk.name}
                className="flex items-start justify-between gap-2 rounded-[var(--radius-lg)] border border-[var(--border)] p-3 text-[13px]"
              >
                <div>
                  <p className="font-semibold text-[var(--text)]">{chk.name}</p>
                  <p className="text-[var(--text-muted)]">{chk.detail}</p>
                </div>
                <Badge variant={chk.passed ? 'success' : 'danger'}>
                  {chk.passed ? 'Pass' : 'Fail'}
                </Badge>
              </div>
            ))}
          </div>
        )}
      </Dialog>

      <Dialog
        open={copilotOpen}
        onOpenChange={(open) => {
          setCopilotOpen(open);
          if (!open) setCopilotError(null);
        }}
        title="AI Workflow Copilot"
        description="Describe your workflow in plain English (or Roman Urdu) and Coreflow will build a validated canvas graph for you."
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
            placeholder="e.g. When a supplier invoice email with PDF arrives, extract vendor and amount, ask reviewer approval if amount > 1000, then create Zoho Books bill..."
            value={copilotPrompt}
            onChange={(e) => setCopilotPrompt(e.target.value)}
          />
          <div className="flex items-center justify-end gap-2">
            <Button
              type="button"
              variant="secondary"
              onClick={() => setCopilotOpen(false)}
              disabled={generateCopilot.isPending}
            >
              Cancel
            </Button>
            <Button
              type="button"
              loading={generateCopilot.isPending}
              onClick={() => void handleGenerateCopilot()}
            >
              <Sparkles className="h-3.5 w-3.5" />
              Generate workflow
            </Button>
          </div>
        </div>
      </Dialog>
    </div>
  );
}
