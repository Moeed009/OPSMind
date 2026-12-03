import { api } from './api';

export type ReviewTaskStatus =
  | 'open'
  | 'escalated'
  | 'claimed'
  | 'approved'
  | 'edited'
  | 'rejected'
  | 'pending';

export interface ReviewTask {
  id: string;
  tenant_id?: string;
  run_id: string;
  run_step_id?: string;
  node_id?: string;
  status: ReviewTaskStatus;
  risk_reason: string;
  proposal: Record<string, any>;
  evidence: Record<string, any>;
  confidence: number | null;
  deadline_at: string;
  claimed_by: string | null;
  decided_by: string | null;
  decided_at: string | null;
  decision_reason: string | null;
  workflow_id?: string | null;
  workflow_name?: string | null;
  department_id?: string | null;
  department_name?: string | null;
  title?: string | null;
  summary?: string | null;
  required_role?: string | null;
  expires_at?: string | null;
  is_legacy_readonly?: boolean;
  created_at?: string;
}

export interface PendingApprovalItem {
  id: string;
  department_id: string | null;
  department_name?: string | null;
  run_id: string;
  workflow_id?: string | null;
  workflow_name?: string | null;
  node_id?: string | null;
  title?: string | null;
  summary?: string | null;
  required_role?: string | null;
  created_at?: string | null;
  expires_at?: string | null;
  status?: string;
  risk_reason?: string | null;
  is_legacy_readonly?: boolean;
}

export interface PendingApprovalsResponse {
  items: PendingApprovalItem[];
  total: number;
}

export async function fetchPendingApprovals(): Promise<PendingApprovalsResponse> {
  const raw = await api<PendingApprovalsResponse | PendingApprovalItem[]>('/reviews');
  if (Array.isArray(raw)) {
    const items = raw.filter((item) => item.department_id != null && !item.is_legacy_readonly);
    return { items, total: items.length };
  }
  const rawItems = Array.isArray(raw?.items) ? raw.items : [];
  const items = rawItems.filter((item) => item.department_id != null && !item.is_legacy_readonly);
  const total = typeof raw?.total === 'number' ? raw.total : items.length;
  return { items, total };
}

export async function fetchReviews(status?: string): Promise<ReviewTask[]> {
  const query = status ? `?status_filter=${encodeURIComponent(status)}` : '';
  const raw = await api<ReviewTask[] | { items?: any[]; total?: number }>(`/reviews${query}`);
  if (Array.isArray(raw)) {
    return raw;
  }
  const items = Array.isArray(raw?.items) ? raw.items : [];
  return items.map((item) => ({
    id: String(item.id),
    tenant_id: item.tenant_id ?? '',
    run_id: String(item.run_id ?? ''),
    run_step_id: item.run_step_id ?? item.node_id ?? '',
    node_id: item.node_id ?? undefined,
    status: (item.status as ReviewTaskStatus) ?? 'pending',
    risk_reason: item.risk_reason ?? item.title ?? item.summary ?? 'Pending workflow approval',
    proposal: item.proposal ?? (item.summary ? { content: item.summary } : {}),
    evidence: item.evidence ?? {},
    confidence: typeof item.confidence === 'number' ? item.confidence : null,
    deadline_at: item.deadline_at ?? item.expires_at ?? item.created_at ?? new Date().toISOString(),
    claimed_by: item.claimed_by ?? null,
    decided_by: item.decided_by ?? null,
    decided_at: item.decided_at ?? null,
    decision_reason: item.decision_reason ?? null,
    workflow_id: item.workflow_id ?? null,
    workflow_name: item.workflow_name ?? null,
    department_id: item.department_id ?? null,
    department_name: item.department_name ?? null,
    title: item.title ?? null,
    summary: item.summary ?? null,
    required_role: item.required_role ?? null,
    expires_at: item.expires_at ?? null,
    is_legacy_readonly: item.is_legacy_readonly ?? false,
    created_at: item.created_at,
  }));
}
