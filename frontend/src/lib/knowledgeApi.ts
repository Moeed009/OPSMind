import { api } from './api';

export interface KnowledgeDocument {
  id: string;
  tenant_id: string;
  department_id?: string | null;
  scope?: 'company_shared' | 'department_private' | string;
  title: string;
  source: string;
  status: string;
  source_url: string | null;
  mime_type?: string | null;
  storage_path?: string | null;
  size_bytes: number | null;
  chunk_count: number;
  preview: string;
  indexed_at: string | null;
  created_at: string;
}

export function fetchKnowledgeDocuments(departmentId?: string | null): Promise<KnowledgeDocument[]> {
  const qs = departmentId ? `?department_id=${encodeURIComponent(departmentId)}` : '';
  return api<KnowledgeDocument[]>(`/knowledge${qs}`);
}

export function createKnowledgeDocument(payload: {
  title: string;
  content: string;
  source_url?: string;
  department_id?: string | null;
  scope?: 'company_shared' | 'department_private';
}): Promise<KnowledgeDocument> {
  return api<KnowledgeDocument>('/knowledge', {
    method: 'POST',
    body: payload,
  });
}

export function uploadKnowledgeDocumentFile(payload: {
  file: File;
  title?: string;
  source_url?: string;
  department_id?: string | null;
  scope?: 'company_shared' | 'department_private';
}): Promise<KnowledgeDocument> {
  const form = new FormData();
  form.append('file', payload.file);
  if (payload.title && payload.title.trim()) form.append('title', payload.title.trim());
  if (payload.source_url && payload.source_url.trim()) form.append('source_url', payload.source_url.trim());
  form.append('scope', payload.scope ?? 'company_shared');
  if (payload.department_id) form.append('department_id', payload.department_id);
  return api<KnowledgeDocument>('/knowledge/upload', {
    method: 'POST',
    body: form,
  });
}

export function deleteKnowledgeDocument(id: string): Promise<void> {
  return api<void>(`/knowledge/${id}`, {
    method: 'DELETE',
  });
}

export interface SyncKnowledgeResult {
  connection_id: string;
  provider: string;
  scope: string;
  synced_count: number;
}

export function syncConnectionKnowledge(connectionId: string): Promise<SyncKnowledgeResult> {
  return api<SyncKnowledgeResult>(`/knowledge/sync/${connectionId}`, {
    method: 'POST',
  });
}
