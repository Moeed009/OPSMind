import { useState } from 'react';
import {
  AlertTriangle,
  BookOpen,
  Bot,
  CheckCircle2,
  ChevronDown,
  ChevronUp,
  Code2,
  Edit3,
  Film,
  MessageSquare,
  Play,
  RotateCcw,
  ShieldAlert,
  XCircle,
} from 'lucide-react';
import { getErrorMessage } from '../lib/api';
import { useDecideDeptApproval, useDeptApprovals, type DeptApprovalOut } from '../lib/deptWorkflowsApi';
import { fetchSocialVideoPreviewUrl, formatVideoDuration } from '../lib/socialVideosApi';
import {
  Badge,
  Button,
  Card,
  EmptyState,
  ErrorState,
  Input,
  Segmented,
  Skeleton,
  Textarea,
  useToast,
} from './kit';

export interface DeptApprovalsPanelProps {
  departmentId: string;
}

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

interface SocialVideoPreviewMeta {
  videoId: string | null;
  filename: string | null;
  durationSeconds: number | null;
  width: number | null;
  height: number | null;
  platforms: string[];
  aspectRatioWarning: string | null;
  queueEmpty: boolean;
}

interface ParsedApprovalSummary {
  subject: string | null;
  body: string | null;
  classificationLabel: string | null;
  classificationConfidence: number | null;
  agentDraft: string | null;
  agentConfidence: number | null;
  extractedData: Record<string, unknown> | null;
  guardrailDecision: string | null;
  guardrailRuleId: string | null;
  matchCount: number | null;
  sources: string[];
  query: string | null;
  socialVideoPreview: SocialVideoPreviewMeta | null;
}

function formatFieldLabel(key: string): string {
  return key
    .replace(/_/g, ' ')
    .replace(/\b\w/g, (c) => c.toUpperCase());
}

function formatFieldValue(val: unknown): string {
  if (val === null || val === undefined || val === '') return '— (missing)';
  if (typeof val === 'boolean') return val ? 'Yes' : 'No';
  if (typeof val === 'object') return JSON.stringify(val);
  return String(val);
}

function summarizeApprovalPayload(payload: Record<string, unknown>): ParsedApprovalSummary {
  let subject: string | null = null;
  let body: string | null = null;
  let classificationLabel: string | null = null;
  let classificationConfidence: number | null = null;
  let agentDraft: string | null = null;
  let agentConfidence: number | null = null;
  let extractedData: Record<string, unknown> | null = null;
  let guardrailDecision: string | null = null;
  let guardrailRuleId: string | null = null;
  let matchCount: number | null = null;
  let sources: string[] = [];
  let query: string | null = null;
  let socialVideoPreview: SocialVideoPreviewMeta | null = null;

  if (payload.social_video_preview && typeof payload.social_video_preview === 'object') {
    const sv = payload.social_video_preview as Record<string, unknown>;
    socialVideoPreview = {
      videoId: typeof sv.video_id === 'string' ? sv.video_id : null,
      filename: typeof sv.filename === 'string' ? sv.filename : null,
      durationSeconds: typeof sv.duration_seconds === 'number' ? sv.duration_seconds : null,
      width: typeof sv.width === 'number' ? sv.width : null,
      height: typeof sv.height === 'number' ? sv.height : null,
      platforms: Array.isArray(sv.platforms) ? sv.platforms.map(String) : [],
      aspectRatioWarning:
        typeof sv.aspect_ratio_warning === 'string' ? sv.aspect_ratio_warning : null,
      queueEmpty: Boolean(sv.queue_empty),
    };
  }

  if (payload.ai_output && typeof payload.ai_output === 'object') {
    const aiOut = payload.ai_output as Record<string, unknown>;
    if (typeof aiOut.text === 'string') agentDraft = aiOut.text;
    if (typeof aiOut.label === 'string') classificationLabel = aiOut.label;
    if (aiOut.data && typeof aiOut.data === 'object' && !Array.isArray(aiOut.data)) {
      extractedData = aiOut.data as Record<string, unknown>;
    }
    if (typeof aiOut.guardrail_decision === 'string') guardrailDecision = aiOut.guardrail_decision;
    if (typeof aiOut.guardrail_rule_id === 'string') guardrailRuleId = aiOut.guardrail_rule_id;
    if (typeof payload.confidence === 'number') agentConfidence = payload.confidence;
    else if (typeof aiOut.confidence === 'number') agentConfidence = aiOut.confidence;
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

    if (key.startsWith('extract') && step.data && typeof step.data === 'object' && !Array.isArray(step.data)) {
      extractedData = step.data as Record<string, unknown>;
      if (typeof step.confidence === 'number' && agentConfidence === null) {
        agentConfidence = step.confidence;
      }
      if (typeof step.guardrail_decision === 'string') guardrailDecision = step.guardrail_decision;
      if (typeof step.guardrail_rule_id === 'string') guardrailRuleId = step.guardrail_rule_id;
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
    extractedData,
    guardrailDecision,
    guardrailRuleId,
    matchCount,
    sources,
    query,
    socialVideoPreview,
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
      return <Badge variant="warning">Needs {item.required_role}</Badge>;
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
  const [videoPreviewUrlById, setVideoPreviewUrlById] = useState<Record<string, string>>({});
  const [videoPreviewLoadingById, setVideoPreviewLoadingById] = useState<Record<string, boolean>>({});
  const [videoPreviewErrorById, setVideoPreviewErrorById] = useState<Record<string, string>>({});

  async function loadApprovalVideoPreview(approvalId: string, videoId: string) {
    setVideoPreviewLoadingById((prev) => ({ ...prev, [approvalId]: true }));
    setVideoPreviewErrorById((prev) => {
      const next = { ...prev };
      delete next[approvalId];
      return next;
    });
    try {
      const res = await fetchSocialVideoPreviewUrl(departmentId, videoId);
      setVideoPreviewUrlById((prev) => ({ ...prev, [approvalId]: res.url }));
    } catch (err) {
      setVideoPreviewErrorById((prev) => ({ ...prev, [approvalId]: getErrorMessage(err) }));
    } finally {
      setVideoPreviewLoadingById((prev) => ({ ...prev, [approvalId]: false }));
    }
  }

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
              ? 'Edited response approved and sent'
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
    <Segmented
      label="Filter approvals"
      value={statusFilter}
      onChange={setStatusFilter}
      options={[
        { value: 'pending', label: 'Pending' },
        { value: 'all', label: 'History' },
      ]}
    />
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
            <div className="border-b border-[var(--border)] px-4 py-3 sm:px-5">
              <div className="flex flex-wrap items-center justify-between gap-2">
                <div className="flex flex-wrap items-center gap-2">
                  {approvalStatusBadge(item)}
                  <span className="font-mono text-xs text-[var(--text-muted)]">
                    {item.node_id}
                  </span>
                  {summary.classificationLabel && (
                    <Badge variant="primary">
                      {summary.classificationLabel}
                      {summary.classificationConfidence != null
                        ? ` (${Math.round(summary.classificationConfidence * 100)}%)`
                        : ''}
                    </Badge>
                  )}
                  {summary.matchCount != null && (
                    <Badge variant={summary.matchCount > 0 ? 'success' : 'neutral'}>
                      <BookOpen className="h-3 w-3" />
                      {summary.matchCount} {summary.matchCount === 1 ? 'source match' : 'source matches'}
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
                    aria-expanded={showRaw}
                    className="inline-flex cursor-pointer items-center gap-1 rounded-[var(--radius-sm)] px-1.5 py-1 text-xs text-[var(--text-muted)] hover:bg-[var(--surface-muted)] hover:text-[var(--text)]"
                  >
                    <Code2 className="h-3 w-3" />
                    {showRaw ? 'Hide JSON' : 'Raw JSON'}
                    {showRaw ? <ChevronUp className="h-3 w-3" /> : <ChevronDown className="h-3 w-3" />}
                  </button>
                </div>
              </div>
            </div>

            <div className="space-y-5 px-4 py-4 sm:px-5">
              {(summary.subject || summary.body || summary.query) && (
                <div className="space-y-1.5">
                  <div className="flex items-center gap-1.5 text-xs font-medium text-[var(--text-subtle)]">
                    <MessageSquare className="h-3.5 w-3.5" />
                    Incoming request
                  </div>
                  {summary.subject && (
                    <p className="text-sm font-medium text-[var(--text)]">{summary.subject}</p>
                  )}
                  {summary.body && (
                    <p className="whitespace-pre-wrap text-[13px] leading-relaxed text-[var(--text-muted)]">{summary.body}</p>
                  )}
                  {!summary.subject && !summary.body && summary.query && (
                    <p className="text-[13px] text-[var(--text-muted)]">{summary.query}</p>
                  )}
                </div>
              )}

              {summary.socialVideoPreview && (
                <div className="space-y-2.5 rounded-[var(--radius-lg)] border border-[var(--border)] bg-[var(--surface-muted)]/50 p-4">
                  <div className="flex flex-wrap items-center justify-between gap-2">
                    <div className="flex items-center gap-1.5 text-xs font-medium text-[var(--text)]">
                      <Film className="h-3.5 w-3.5 text-[var(--primary)]" />
                      Uploaded video to publish
                    </div>
                    <div className="flex flex-wrap items-center gap-1.5">
                      {summary.socialVideoPreview.platforms.map((plat) => (
                        <Badge key={plat} variant="neutral" className="capitalize">
                          {plat}
                        </Badge>
                      ))}
                    </div>
                  </div>

                  {summary.socialVideoPreview.queueEmpty || !summary.socialVideoPreview.videoId ? (
                    <p className="text-xs text-[var(--text-muted)]">
                      No unpublished uploaded video is currently in the queue. Approving will skip
                      publishing.
                    </p>
                  ) : (
                    <div className="space-y-2">
                      <div className="flex flex-wrap items-center justify-between gap-2 text-xs text-[var(--text-muted)]">
                        <span className="font-medium text-[var(--text)]">
                          {summary.socialVideoPreview.filename ?? 'Uploaded MP4'}
                        </span>
                        <span>
                          {summary.socialVideoPreview.width && summary.socialVideoPreview.height
                            ? `${summary.socialVideoPreview.width}x${summary.socialVideoPreview.height}`
                            : ''}
                          {summary.socialVideoPreview.durationSeconds != null
                            ? ` · ${formatVideoDuration(summary.socialVideoPreview.durationSeconds)}`
                            : ''}
                        </span>
                      </div>

                      {summary.socialVideoPreview.aspectRatioWarning && (
                        <div className="flex items-start gap-1.5 rounded-[var(--radius-md)] bg-[var(--warning)]/10 px-2.5 py-1.5 text-xs text-[var(--text)]">
                          <AlertTriangle className="mt-0.5 h-3.5 w-3.5 shrink-0 text-[var(--warning)]" />
                          <span>{summary.socialVideoPreview.aspectRatioWarning}</span>
                        </div>
                      )}

                      {videoPreviewUrlById[item.id] ? (
                        <video
                          src={videoPreviewUrlById[item.id]}
                          controls
                          playsInline
                          className="max-h-72 w-full rounded-[var(--radius-md)] bg-black"
                        />
                      ) : (
                        <Button
                          size="sm"
                          variant="secondary"
                          loading={Boolean(videoPreviewLoadingById[item.id])}
                          onClick={() =>
                            void loadApprovalVideoPreview(
                              item.id,
                              summary.socialVideoPreview!.videoId!,
                            )
                          }
                        >
                          <Play className="h-3.5 w-3.5" />
                          Load video preview
                        </Button>
                      )}

                      {videoPreviewErrorById[item.id] && (
                        <p className="text-xs text-[var(--danger)]">
                          {videoPreviewErrorById[item.id]}
                        </p>
                      )}
                    </div>
                  )}
                </div>
              )}

              {(summary.agentDraft || editing[item.id]) && (
                <div className="space-y-2.5 rounded-[var(--radius-lg)] bg-[var(--surface-muted)] p-4">
                  <div className="flex flex-wrap items-center justify-between gap-2">
                    <div className="flex items-center gap-1.5 text-xs font-medium text-[var(--primary)]">
                      <Bot className="h-3.5 w-3.5" />
                      {editing[item.id] ? 'Edit before sending' : 'AI proposed response'}
                    </div>
                    <div className="flex items-center gap-2">
                      {summary.agentConfidence != null && (
                        <span className="text-xs tabular-nums text-[var(--text-muted)]">
                          {Math.round(summary.agentConfidence * 100)}% confidence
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
                            className="inline-flex h-7 items-center gap-1.5 rounded-[var(--radius-md)] border border-[var(--border)] bg-[var(--surface)] px-2 text-xs font-medium text-[var(--text)] hover:border-[var(--primary)] cursor-pointer"
                          >
                            <Edit3 className="h-3 w-3" />
                            Edit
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
                            className="inline-flex h-7 items-center gap-1.5 rounded-[var(--radius-md)] border border-[var(--border)] bg-[var(--surface)] px-2 text-xs font-medium text-[var(--text-muted)] hover:text-[var(--text)] cursor-pointer"
                          >
                            <RotateCcw className="h-3 w-3" />
                            Reset
                          </button>
                        ))}
                    </div>
                  </div>
                  {isPendingItem && editing[item.id] ? (
                    <Textarea
                      aria-label="Edited response"
                      rows={7}
                      value={editedDrafts[item.id] ?? summary.agentDraft ?? ''}
                      onChange={(e) =>
                        setEditedDrafts((prev) => ({ ...prev, [item.id]: e.target.value }))
                      }
                    />
                  ) : (
                    <p className="whitespace-pre-wrap text-sm leading-relaxed text-[var(--text)]">
                      {editedDrafts[item.id] ?? summary.agentDraft}
                    </p>
                  )}
                  {summary.sources.length > 0 && (
                    <div className="flex flex-wrap items-center gap-1.5 pt-1">
                      <span className="text-xs text-[var(--text-subtle)]">Sources</span>
                      {summary.sources.map((src) => (
                        <Badge key={src} variant="neutral" size="xs">
                          {src}
                        </Badge>
                      ))}
                    </div>
                  )}
                </div>
              )}

              {summary.extractedData && Object.keys(summary.extractedData).length > 0 && (
                <div className="space-y-3 rounded-[var(--radius-lg)] bg-[var(--surface-muted)] p-4">
                  <div className="flex flex-wrap items-center justify-between gap-2">
                    <div className="flex items-center gap-1.5 text-xs font-medium text-[var(--primary)]">
                      <Bot className="h-3.5 w-3.5" />
                      Extracted data for review
                    </div>
                    <div className="flex items-center gap-2">
                      {summary.guardrailDecision === 'escalated' && (
                        <Badge variant="warning" size="xs">
                          Low confidence{summary.guardrailRuleId ? ` · ${summary.guardrailRuleId}` : ''}
                        </Badge>
                      )}
                      {summary.agentConfidence != null && (
                        <span className="text-xs tabular-nums text-[var(--text-muted)]">
                          {Math.round(summary.agentConfidence * 100)}% confidence
                        </span>
                      )}
                    </div>
                  </div>
                  <dl className="grid grid-cols-1 gap-x-6 gap-y-2.5 text-sm sm:grid-cols-2">
                    {Object.entries(summary.extractedData).map(([k, v]) => {
                      const missing = v === null || v === undefined || v === '';
                      return (
                        <div key={k}>
                          <dt className="text-xs text-[var(--text-muted)]">{formatFieldLabel(k)}</dt>
                          <dd
                            className={`mt-0.5 font-medium ${
                              missing ? 'text-[var(--warning)]' : 'text-[var(--text)]'
                            }`}
                          >
                            {formatFieldValue(v)}
                          </dd>
                        </div>
                      );
                    })}
                  </dl>
                </div>
              )}

              {(showRaw || (!summary.subject && !summary.agentDraft && !summary.extractedData)) && (
                <pre className="max-h-48 overflow-y-auto rounded-[var(--radius-lg)] bg-[var(--surface-muted)] p-3 font-mono text-xs text-[var(--text)]">
                  {JSON.stringify(item.payload, null, 2)}
                </pre>
              )}

              {isPendingItem ? (
                <div className="flex flex-col gap-2 border-t border-[var(--border)] pt-4 sm:flex-row sm:items-center">
                  <div className="flex-1">
                    <Input
                      aria-label={`Comment for ${item.node_id}`}
                      placeholder="Add a comment (optional)"
                      disabled={Boolean(cardInFlight)}
                      value={comments[item.id] ?? ''}
                      onChange={(e) => setComments((prev) => ({ ...prev, [item.id]: e.target.value }))}
                    />
                  </div>
                  <div className="flex items-center gap-2">
                    <Button
                      type="button"
                      variant="secondary"
                      className="hover:border-[var(--danger)]/40 hover:text-[var(--danger)]"
                      loading={cardInFlight === 'reject'}
                      disabled={Boolean(cardInFlight)}
                      onClick={() => void handleDecision(item.id, 'reject', summary.agentDraft)}
                    >
                      <XCircle className="h-3.5 w-3.5" />
                      Reject
                    </Button>
                    <Button
                      type="button"
                      variant="primary"
                      loading={cardInFlight === 'approve'}
                      disabled={Boolean(cardInFlight)}
                      onClick={() => void handleDecision(item.id, 'approve', summary.agentDraft)}
                    >
                      <CheckCircle2 className="h-3.5 w-3.5" />
                      {editing[item.id] &&
                      (editedDrafts[item.id] ?? '').trim() !== (summary.agentDraft ?? '').trim()
                        ? 'Approve and send edited'
                        : 'Approve'}
                    </Button>
                  </div>
                </div>
              ) : (
                item.comment && (
                  <div className="border-t border-[var(--border)] pt-3 text-[13px] text-[var(--text-muted)]">
                    <span className="font-medium text-[var(--text)]">Decision note:</span>{' '}
                    {item.comment}
                  </div>
                )
              )}
            </div>
          </Card>
        );
      })}
    </div>
  );
}
