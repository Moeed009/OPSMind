import { useState } from 'react';
import {
  BookOpen,
  Bot,
  CheckCircle2,
  ChevronDown,
  ChevronUp,
  Code2,
  Edit3,
  MessageSquare,
  RotateCcw,
  ShieldAlert,
  Sparkles,
  XCircle,
} from 'lucide-react';
import { getErrorMessage } from '../lib/api';
import { useDecideDeptApproval, useDeptApprovals, type DeptApprovalOut } from '../lib/deptWorkflowsApi';
import {
  Badge,
  Button,
  Card,
  CardContent,
  CardHeader,
  EmptyState,
  ErrorState,
  Input,
  Skeleton,
  useToast,
} from './ui';

export interface DeptApprovalsPanelProps {
  departmentId: string;
}

/**
 * Safely parse a payload entry that may be an object OR a truncated/stringified JSON preview
 * produced by legacy `_redact_dict(context)`.
 */
function parseStepValue(val: unknown): Record<string, unknown> | null {
  if (!val) return null;
  if (typeof val === 'object' && !Array.isArray(val)) {
    return val as Record<string, unknown>;
  }
  if (typeof val === 'string') {
    const trimmed = val.trim();
    try {
      const parsed: unknown = JSON.parse(trimmed);
      if (parsed && typeof parsed === 'object' && !Array.isArray(parsed)) {
        return parsed as Record<string, unknown>;
      }
    } catch {
      const extracted: Record<string, unknown> = {};
      const textMatch = /"text"\s*:\s*"((?:[^"\\]|\\.)*)/s.exec(trimmed);
      if (textMatch?.[1]) {
        extracted.text = textMatch[1].replace(/\\n/g, '\n').replace(/\\"/g, '"');
      }
      const subjectMatch = /"subject"\s*:\s*"((?:[^"\\]|\\.)*)"/.exec(trimmed);
      if (subjectMatch?.[1]) {
        extracted.subject = subjectMatch[1].replace(/\\"/g, '"');
      }
      const bodyMatch = /"body"\s*:\s*"((?:[^"\\]|\\.)*)/.exec(trimmed);
      if (bodyMatch?.[1]) {
        const rawBody = bodyMatch[1].replace(/\\n/g, '\n').replace(/\\"/g, '"');
        if (!rawBody.startsWith('{')) extracted.body = rawBody;
      }
      const labelMatch = /"label"\s*:\s*"([^"]+)"/.exec(trimmed);
      if (labelMatch?.[1]) {
        extracted.label = labelMatch[1];
      }
      const confMatch = /"confidence"\s*:\s*([0-9.]+)/.exec(trimmed);
      if (confMatch?.[1]) {
        extracted.confidence = Number(confMatch[1]);
      }
      const queryMatch = /"query"\s*:\s*"((?:[^"\\]|\\.)*)/.exec(trimmed);
      if (queryMatch?.[1]) {
        extracted.query = queryMatch[1].replace(/\\n/g, ' ').replace(/\\"/g, '"');
      }
      const mcMatch = /"match_count"\s*:\s*(\d+)/.exec(trimmed);
      if (mcMatch?.[1]) {
        extracted.match_count = Number(mcMatch[1]);
      }
      if (Object.keys(extracted).length > 0) return extracted;
    }
  }
  return null;
}

interface ParsedApprovalSummary {
  subject: string | null;
  body: string | null;
  classificationLabel: string | null;
  classificationConfidence: number | null;
  agentDraft: string | null;
  agentConfidence: number | null;
  matchCount: number | null;
  sources: string[];
  query: string | null;
}

function summarizeApprovalPayload(payload: Record<string, unknown>): ParsedApprovalSummary {
  let subject: string | null = null;
  let body: string | null = null;
  let classificationLabel: string | null = null;
  let classificationConfidence: number | null = null;
  let agentDraft: string | null = null;
  let agentConfidence: number | null = null;
  let matchCount: number | null = null;
  let sources: string[] = [];
  let query: string | null = null;

  if (payload.ai_output && typeof payload.ai_output === 'object') {
    const aiOut = payload.ai_output as Record<string, unknown>;
    if (typeof aiOut.text === 'string') agentDraft = aiOut.text;
    if (typeof aiOut.label === 'string') classificationLabel = aiOut.label;
    if (typeof payload.confidence === 'number') agentConfidence = payload.confidence;
  }

  for (const [key, rawVal] of Object.entries(payload)) {
    const step = parseStepValue(rawVal);
    if (!step) continue;

    if (key === 'trigger') {
      if (typeof step.subject === 'string' && step.subject.trim()) subject = step.subject.trim();
      if (typeof step.question === 'string' && step.question.trim() && !subject) {
        subject = step.question.trim();
      }
      if (typeof step.body === 'string' && step.body.trim()) body = step.body.trim();
      else if (typeof step.text === 'string' && step.text.trim() && step.text !== subject) {
        body = step.text.trim();
      }
      continue;
    }

    if (key.startsWith('classify') || typeof step.label === 'string') {
      if (typeof step.label === 'string') classificationLabel = step.label;
      if (typeof step.confidence === 'number') classificationConfidence = step.confidence;
    }

    if (key.startsWith('retrieve') || step.mode === 'knowledge') {
      if (typeof step.match_count === 'number') matchCount = step.match_count;
      if (typeof step.query === 'string' && step.query.trim()) query = step.query.trim();
      if (Array.isArray(step.sources)) {
        sources = step.sources.filter((s): s is string => typeof s === 'string');
      }
    }

    if (key.startsWith('agent') || key.startsWith('ai') || typeof step.text === 'string') {
      if (typeof step.text === 'string' && step.text.trim()) {
        agentDraft = step.text.trim();
      }
      if (typeof step.confidence === 'number') {
        agentConfidence = step.confidence;
      }
      if (Array.isArray(step.sources) && sources.length === 0) {
        sources = step.sources.filter((s): s is string => typeof s === 'string');
      }
    }
  }

  return {
    subject,
    body,
    classificationLabel,
    classificationConfidence,
    agentDraft,
    agentConfidence,
    matchCount,
    sources,
    query,
  };
}

function approvalStatusBadge(item: DeptApprovalOut) {
  switch (item.status) {
    case 'approved':
      return <Badge variant="success">Approved</Badge>;
    case 'rejected':
      return <Badge variant="danger">Rejected</Badge>;
    case 'expired':
      return <Badge variant="neutral">Expired</Badge>;
    case 'pending':
    default:
      return <Badge variant="warning">Pending ({item.required_role})</Badge>;
  }
}

export function DeptApprovalsPanel({ departmentId }: DeptApprovalsPanelProps) {
  const { toast } = useToast();
  const [statusFilter, setStatusFilter] = useState<'pending' | 'all'>('pending');
  const approvalsQuery = useDeptApprovals(departmentId, statusFilter);
  const decide = useDecideDeptApproval(departmentId);

  const [inFlightById, setInFlightById] = useState<Record<string, 'approve' | 'reject' | undefined>>({});
  const [comments, setComments] = useState<Record<string, string>>({});
  const [rawOpen, setRawOpen] = useState<Record<string, boolean>>({});
  const [editing, setEditing] = useState<Record<string, boolean>>({});
  const [editedDrafts, setEditedDrafts] = useState<Record<string, string>>({});

  async function handleDecision(
    approvalId: string,
    decision: 'approve' | 'reject',
    originalDraft?: string | null,
  ) {
    setInFlightById((prev) => ({ ...prev, [approvalId]: decision }));
    try {
      const customText = editedDrafts[approvalId];
      const hasEdits =
        decision === 'approve' &&
        typeof customText === 'string' &&
        customText.trim().length > 0 &&
        customText.trim() !== (originalDraft ?? '').trim();

      await decide.mutateAsync({
        approvalId,
        decision,
        comment: comments[approvalId]?.trim() || undefined,
        edited_text: hasEdits ? customText.trim() : undefined,
      });
      toast({
        variant: decision === 'approve' ? 'success' : 'warning',
        title:
          decision === 'approve'
            ? hasEdits
              ? 'Edited response approved & sent'
              : 'Approval granted'
            : 'Approval rejected',
      });
    } catch (err) {
      toast({
        variant: 'danger',
        title: 'Decision failed',
        description: getErrorMessage(err),
      });
    } finally {
      setInFlightById((prev) => ({ ...prev, [approvalId]: undefined }));
    }
  }

  const filterBar = (
    <div className="flex items-center justify-between gap-2">
      <div
        role="group"
        aria-label="Filter approvals"
        className="inline-flex rounded-[var(--radius-md)] border border-[var(--border)] bg-[var(--surface-muted)] p-0.5"
      >
        <button
          type="button"
          aria-pressed={statusFilter === 'pending'}
          onClick={() => setStatusFilter('pending')}
          className={`rounded-[var(--radius-sm)] px-3 py-1 text-xs font-medium transition-colors cursor-pointer ${
            statusFilter === 'pending'
              ? 'bg-[var(--surface)] text-[var(--text)] shadow-[var(--shadow-xs)]'
              : 'text-[var(--text-muted)] hover:text-[var(--text)]'
          }`}
        >
          Pending
        </button>
        <button
          type="button"
          aria-pressed={statusFilter === 'all'}
          onClick={() => setStatusFilter('all')}
          className={`rounded-[var(--radius-sm)] px-3 py-1 text-xs font-medium transition-colors cursor-pointer ${
            statusFilter === 'all'
              ? 'bg-[var(--surface)] text-[var(--text)] shadow-[var(--shadow-xs)]'
              : 'text-[var(--text-muted)] hover:text-[var(--text)]'
          }`}
        >
          History
        </button>
      </div>
    </div>
  );

  if (approvalsQuery.isLoading) {
    return (
      <div className="space-y-4">
        {filterBar}
        <div className="space-y-3">
          <Skeleton className="h-32 w-full" />
          <Skeleton className="h-32 w-full" />
        </div>
      </div>
    );
  }

  if (approvalsQuery.isError) {
    return (
      <div className="space-y-4">
        {filterBar}
        <ErrorState
          title="Could not load approvals"
          message={getErrorMessage(approvalsQuery.error)}
          onRetry={() => void approvalsQuery.refetch()}
        />
      </div>
    );
  }

  const approvals = approvalsQuery.data ?? [];
  if (approvals.length === 0) {
    return (
      <div className="space-y-4">
        {filterBar}
        <EmptyState
          icon={ShieldAlert}
          title={statusFilter === 'pending' ? 'No pending approvals' : 'No approval history'}
          description={
            statusFilter === 'pending'
              ? 'Workflow approval gates and low-confidence AI steps awaiting review will appear here.'
              : 'Completed, rejected, and expired workflow approvals will appear here.'
          }
        />
      </div>
    );
  }

  return (
    <div className="space-y-4">
      {filterBar}
      {approvals.map((item: DeptApprovalOut) => {
        const summary = summarizeApprovalPayload(item.payload ?? {});
        const showRaw = Boolean(rawOpen[item.id]);
        const isPendingItem = item.status === 'pending';
        const cardInFlight = inFlightById[item.id];

        return (
          <Card key={item.id} className="overflow-hidden">
            <CardHeader className="border-b border-[var(--border)] bg-[var(--surface-muted)]/40 pb-3">
              <div className="flex flex-wrap items-center justify-between gap-2">
                <div className="flex flex-wrap items-center gap-2">
                  {approvalStatusBadge(item)}
                  <span className="font-mono text-xs text-[var(--text-muted)]">
                    Gate: {item.node_id}
                  </span>
                  {summary.classificationLabel && (
                    <Badge variant="primary">
                      <Sparkles className="h-3 w-3" />
                      {summary.classificationLabel.toUpperCase()}
                      {summary.classificationConfidence != null
                        ? ` (${Math.round(summary.classificationConfidence * 100)}%)`
                        : ''}
                    </Badge>
                  )}
                  {summary.matchCount != null && (
                    <Badge variant={summary.matchCount > 0 ? 'success' : 'neutral'}>
                      <BookOpen className="h-3 w-3" />
                      {summary.matchCount} {summary.matchCount === 1 ? 'KB match' : 'KB matches'}
                    </Badge>
                  )}
                </div>

                <div className="flex items-center gap-3">
                  <span className="text-xs text-[var(--text-subtle)]">
                    {new Date(item.created_at).toLocaleString()}
                  </span>
                  <button
                    type="button"
                    onClick={() => setRawOpen((prev) => ({ ...prev, [item.id]: !prev[item.id] }))}
                    className="inline-flex items-center gap-1 rounded-[var(--radius-sm)] border border-[var(--border)] bg-[var(--surface)] px-2 py-1 text-[11px] font-medium text-[var(--text-muted)] hover:text-[var(--text)] cursor-pointer"
                  >
                    <Code2 className="h-3 w-3" />
                    {showRaw ? 'Hide JSON' : 'Raw JSON'}
                    {showRaw ? <ChevronUp className="h-3 w-3" /> : <ChevronDown className="h-3 w-3" />}
                  </button>
                </div>
              </div>
            </CardHeader>

            <CardContent className="space-y-4 pt-4">
              {(summary.subject || summary.body || summary.query) && (
                <div className="rounded-[var(--radius-md)] border border-[var(--border)] bg-[var(--bg)]/60 p-3 space-y-1">
                  <div className="flex items-center gap-1.5 text-[11px] font-semibold uppercase tracking-wider text-[var(--text-muted)]">
                    <MessageSquare className="h-3.5 w-3.5 text-[var(--primary)]" />
                    Incoming Request
                  </div>
                  {summary.subject && (
                    <p className="text-xs font-semibold text-[var(--text)]">{summary.subject}</p>
                  )}
                  {summary.body && (
                    <p className="text-xs leading-relaxed text-[var(--text-muted)]">{summary.body}</p>
                  )}
                  {!summary.subject && !summary.body && summary.query && (
                    <p className="text-xs text-[var(--text-muted)]">{summary.query}</p>
                  )}
                </div>
              )}

              {(summary.agentDraft || editing[item.id]) && (
                <div className="rounded-[var(--radius-md)] border border-[var(--primary)]/30 bg-[var(--primary-soft)]/40 p-3.5 space-y-2">
                  <div className="flex flex-wrap items-center justify-between gap-2">
                    <div className="flex items-center gap-1.5 text-[11px] font-semibold uppercase tracking-wider text-[var(--primary)]">
                      <Bot className="h-3.5 w-3.5" />
                      {editing[item.id] ? 'Edit Response Before Sending' : 'AI Proposed Response'}
                    </div>
                    <div className="flex items-center gap-2">
                      {summary.agentConfidence != null && (
                        <span className="font-mono text-[11px] text-[var(--text-muted)]">
                          Confidence: {Math.round(summary.agentConfidence * 100)}%
                        </span>
                      )}
                      {isPendingItem &&
                        (!editing[item.id] ? (
                          <button
                            type="button"
                            onClick={() => {
                              setEditedDrafts((prev) => ({
                                ...prev,
                                [item.id]: prev[item.id] ?? summary.agentDraft ?? '',
                              }));
                              setEditing((prev) => ({ ...prev, [item.id]: true }));
                            }}
                            className="inline-flex items-center gap-1 rounded-[var(--radius-sm)] border border-[var(--border)] bg-[var(--surface)] px-2 py-0.5 text-[11px] font-medium text-[var(--text)] hover:border-[var(--primary)] cursor-pointer"
                          >
                            <Edit3 className="h-3 w-3" />
                            Edit Response
                          </button>
                        ) : (
                          <button
                            type="button"
                            onClick={() => {
                              setEditedDrafts((prev) => ({
                                ...prev,
                                [item.id]: summary.agentDraft ?? '',
                              }));
                              setEditing((prev) => ({ ...prev, [item.id]: false }));
                            }}
                            className="inline-flex items-center gap-1 rounded-[var(--radius-sm)] border border-[var(--border)] bg-[var(--surface)] px-2 py-0.5 text-[11px] font-medium text-[var(--text-muted)] hover:text-[var(--text)] cursor-pointer"
                          >
                            <RotateCcw className="h-3 w-3" />
                            Reset
                          </button>
                        ))}
                    </div>
                  </div>
                  {isPendingItem && editing[item.id] ? (
                    <textarea
                      rows={6}
                      value={editedDrafts[item.id] ?? summary.agentDraft ?? ''}
                      onChange={(e) =>
                        setEditedDrafts((prev) => ({ ...prev, [item.id]: e.target.value }))
                      }
                      className="block w-full rounded-[var(--radius-md)] border border-[var(--primary)]/50 bg-[var(--surface)] px-3 py-2 text-xs leading-relaxed text-[var(--text)] focus:border-[var(--primary)] focus:outline-none"
                    />
                  ) : (
                    <p className="whitespace-pre-wrap text-xs leading-relaxed text-[var(--text)]">
                      {editedDrafts[item.id] ?? summary.agentDraft}
                    </p>
                  )}
                  {summary.sources.length > 0 && (
                    <div className="flex flex-wrap items-center gap-1.5 pt-1">
                      <span className="text-[11px] text-[var(--text-subtle)]">Cited Sources:</span>
                      {summary.sources.map((src) => (
                        <Badge key={src} variant="neutral" size="xs">
                          {src}
                        </Badge>
                      ))}
                    </div>
                  )}
                </div>
              )}

              {(showRaw || (!summary.subject && !summary.agentDraft)) && (
                <pre className="max-h-48 overflow-y-auto rounded-[var(--radius-md)] border border-[var(--border)] bg-[var(--surface-muted)] p-3 font-mono text-xs text-[var(--text)]">
                  {JSON.stringify(item.payload, null, 2)}
                </pre>
              )}

              {isPendingItem ? (
                <div className="flex flex-col gap-2 border-t border-[var(--border)] pt-3 sm:flex-row sm:items-center">
                  <div className="flex-1">
                    <Input
                      aria-label={`Comment for ${item.node_id}`}
                      placeholder="Optional reviewer comment..."
                      disabled={Boolean(cardInFlight)}
                      value={comments[item.id] ?? ''}
                      onChange={(e) => setComments((prev) => ({ ...prev, [item.id]: e.target.value }))}
                    />
                  </div>
                  <div className="flex items-center gap-2">
                    <Button
                      type="button"
                      size="sm"
                      variant="danger"
                      loading={cardInFlight === 'reject'}
                      disabled={Boolean(cardInFlight)}
                      onClick={() => void handleDecision(item.id, 'reject', summary.agentDraft)}
                    >
                      <XCircle className="h-3.5 w-3.5" />
                      Reject
                    </Button>
                    <Button
                      type="button"
                      size="sm"
                      variant="primary"
                      loading={cardInFlight === 'approve'}
                      disabled={Boolean(cardInFlight)}
                      onClick={() => void handleDecision(item.id, 'approve', summary.agentDraft)}
                    >
                      <CheckCircle2 className="h-3.5 w-3.5" />
                      {editing[item.id] &&
                      (editedDrafts[item.id] ?? '').trim() !== (summary.agentDraft ?? '').trim()
                        ? 'Approve & Send Edited'
                        : 'Approve'}
                    </Button>
                  </div>
                </div>
              ) : (
                item.comment && (
                  <div className="border-t border-[var(--border)] pt-3 text-xs text-[var(--text-muted)]">
                    <span className="font-medium text-[var(--text)]">Decision note:</span>{' '}
                    {item.comment}
                  </div>
                )
              )}
            </CardContent>
          </Card>
        );
      })}
    </div>
  );
}
