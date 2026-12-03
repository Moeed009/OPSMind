import { api } from './api';

export interface AuditLogItem {
  id: string;
  actor_user_id: string | null;
  actor_email?: string | null;
  action: string;
  entity_type: string;
  entity_id: string | null;
  metadata?: Record<string, unknown> | null;
  details?: Record<string, unknown> | null;
  created_at: string;
}

export interface AuditLogListResponse {
  items: AuditLogItem[];
  total: number;
}

export interface FetchAuditLogsParams {
  limit?: number;
  offset?: number;
  action?: string;
  entity_type?: string;
}

export function fetchAuditLogs(params: FetchAuditLogsParams = {}): Promise<AuditLogListResponse> {
  const qs = new URLSearchParams();
  qs.set('limit', String(params.limit ?? 20));
  qs.set('offset', String(params.offset ?? 0));
  if (params.action && params.action.trim()) {
    qs.set('action', params.action.trim());
  }
  if (params.entity_type && params.entity_type.trim()) {
    qs.set('entity_type', params.entity_type.trim());
  }
  return api<AuditLogListResponse>(`/audit-logs?${qs.toString()}`);
}
