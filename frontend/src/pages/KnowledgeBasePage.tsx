import { useState, type FormEvent } from 'react';
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { BookOpen, CheckCircle2, Cloud, FileText, Plus, Trash2, Upload } from 'lucide-react';
import {
  createKnowledgeDocument,
  deleteKnowledgeDocument,
  fetchKnowledgeDocuments,
  uploadKnowledgeDocumentFile,
  type KnowledgeDocument,
} from '../lib/knowledgeApi';
import { getErrorMessage } from '../lib/api';
import { useDepartments } from '../lib/departmentsApi';
import { useActiveTenant } from '../lib/hooks';
import {
  Alert,
  Badge,
  Button,
  Card,
  CardContent,
  CardHeader,
  ConfirmDialog,
  Dialog,
  EmptyState,
  ErrorState,
  Input,
  PageHeader,
  Select,
  Skeleton,
  useToast,
} from '../components/ui';

const MAX_UPLOAD_BYTES = 10 * 1024 * 1024;

export default function KnowledgeBasePage() {
  const { active } = useActiveTenant();
  const queryClient = useQueryClient();
  const { toast } = useToast();
  const isCompanyAdmin = active?.role === 'owner' || active?.role === 'admin';

  const [inputMode, setInputMode] = useState<'file' | 'text'>('file');
  const [selectedFile, setSelectedFile] = useState<File | null>(null);
  const [title, setTitle] = useState('');
  const [content, setContent] = useState('');
  const [sourceUrl, setSourceUrl] = useState('');
  const [scope, setScope] = useState<'company_shared' | 'department_private'>('company_shared');
  const [departmentId, setDepartmentId] = useState('');
  const [filterDeptId, setFilterDeptId] = useState('');
  const [formOpen, setFormOpen] = useState(false);
  const [formError, setFormError] = useState<string | null>(null);
  const [confirmDelete, setConfirmDelete] = useState<KnowledgeDocument | null>(null);

  const { data: departments = [] } = useDepartments();
  const writableDepartments = departments.filter(
    (d) => isCompanyAdmin || d.my_effective_role === 'admin' || d.my_effective_role === 'builder',
  );
  const canEdit = isCompanyAdmin || writableDepartments.length > 0;

  const {
    data: docs = [],
    isLoading,
    isError,
    error,
    refetch,
  } = useQuery({
    queryKey: ['knowledge', active?.id, filterDeptId],
    queryFn: () => fetchKnowledgeDocuments(filterDeptId || undefined),
    enabled: Boolean(active?.id),
  });

  const resetForm = () => {
    setTitle('');
    setContent('');
    setSourceUrl('');
    setSelectedFile(null);
    setFormOpen(false);
    setFormError(null);
  };

  const createMut = useMutation({
    mutationFn: createKnowledgeDocument,
    onSuccess: () => {
      resetForm();
      void queryClient.invalidateQueries({ queryKey: ['knowledge', active?.id] });
      toast({
        variant: 'success',
        title: 'Document indexed',
        description: 'Saved to Supabase Storage and indexed for workflow Retrieve nodes.',
      });
    },
    onError: (err: unknown) => {
      setFormError(getErrorMessage(err));
    },
  });

  const uploadMut = useMutation({
    mutationFn: uploadKnowledgeDocumentFile,
    onSuccess: () => {
      resetForm();
      void queryClient.invalidateQueries({ queryKey: ['knowledge', active?.id] });
      toast({
        variant: 'success',
        title: 'File uploaded & indexed',
        description: 'Document saved to Supabase Storage (knowledge-docs) and chunks embedded.',
      });
    },
    onError: (err: unknown) => {
      setFormError(getErrorMessage(err));
    },
  });

  const deleteMut = useMutation({
    mutationFn: deleteKnowledgeDocument,
    onSuccess: () => {
      void queryClient.invalidateQueries({ queryKey: ['knowledge', active?.id] });
      toast({
        variant: 'success',
        title: 'Document deleted',
      });
      setConfirmDelete(null);
    },
    onError: (err: unknown) => {
      toast({
        variant: 'danger',
        title: 'Could not delete document',
        description: getErrorMessage(err),
      });
    },
  });

  const handleSubmit = (e: FormEvent) => {
    e.preventDefault();
    if (scope === 'department_private' && !departmentId) {
      setFormError('Please select a department for Department Private scope.');
      return;
    }

    if (inputMode === 'file') {
      if (!selectedFile) {
        setFormError('Please choose a document file (.pdf, .docx, .txt, or .md) to upload.');
        return;
      }
      if (selectedFile.size > MAX_UPLOAD_BYTES) {
        setFormError('File exceeds the 10 MB maximum upload limit.');
        return;
      }
      uploadMut.mutate({
        file: selectedFile,
        title: title.trim() || undefined,
        source_url: sourceUrl.trim() || undefined,
        scope,
        department_id: scope === 'department_private' && departmentId ? departmentId : null,
      });
      return;
    }

    if (!title.trim() || content.trim().length < 10) {
      setFormError('Please provide a title and at least 10 characters of content.');
      return;
    }
    createMut.mutate({
      title: title.trim(),
      content: content.trim(),
      source_url: sourceUrl.trim() || undefined,
      scope,
      department_id: scope === 'department_private' && departmentId ? departmentId : null,
    });
  };

  return (
    <div className="space-y-6">
      <PageHeader
        title="Knowledge Base"
        description="Upload operational playbooks and SOPs used by workflow Retrieve and AI Agent steps."
        actions={
          <div className="flex flex-wrap items-center gap-2">
            {departments.length > 0 && (
              <Select
                aria-label="Filter by department"
                value={filterDeptId}
                onChange={(e) => setFilterDeptId(e.target.value)}
              >
                <option value="">All accessible docs</option>
                {departments.map((d) => (
                  <option key={d.id} value={d.id}>
                    {d.name}
                  </option>
                ))}
              </Select>
            )}
            <Badge variant="success">
              <BookOpen className="h-3 w-3" />
              RAG Context Store
            </Badge>
            {canEdit && (
              <Button
                size="sm"
                onClick={() => {
                  setFormError(null);
                  setScope(isCompanyAdmin ? 'company_shared' : 'department_private');
                  if (!isCompanyAdmin && writableDepartments[0]) {
                    setDepartmentId(writableDepartments[0].id);
                  }
                  setFormOpen(true);
                }}
              >
                <Plus className="h-4 w-4" />
                Add Document
              </Button>
            )}
          </div>
        }
      />

      {isLoading ? (
        <div className="grid grid-cols-1 gap-4 md:grid-cols-2">
          <Skeleton className="h-40 w-full" />
          <Skeleton className="h-40 w-full" />
        </div>
      ) : isError ? (
        <ErrorState
          title="Could not load knowledge base"
          message={getErrorMessage(error)}
          onRetry={() => void refetch()}
        />
      ) : docs.length === 0 ? (
        <EmptyState
          icon={FileText}
          title="No Knowledge Documents Indexed"
          description="Add your company SOPs and policies so workflow Retrieve nodes can ground AI responses in verified facts."
          action={
            canEdit ? (
              <Button size="sm" onClick={() => setFormOpen(true)}>
                <Plus className="h-4 w-4" />
                Add Document
              </Button>
            ) : undefined
          }
        />
      ) : (
        <div className="grid grid-cols-1 gap-4 md:grid-cols-2">
          {docs.map((doc) => (
            <Card key={doc.id} className="flex flex-col justify-between gap-4">
              <div className="space-y-2">
                <CardHeader className="pb-1">
                  <div className="flex items-start justify-between gap-3">
                    <div className="flex min-w-0 items-center gap-2">
                      <FileText className="h-4 w-4 shrink-0 text-[var(--primary)]" />
                      <h3 className="truncate text-sm font-semibold text-[var(--text)]">
                        {doc.title}
                      </h3>
                    </div>
                    <div className="flex items-center gap-1.5">
                      {doc.storage_path && (
                        <Badge variant="neutral">
                          <Cloud className="h-3 w-3" />
                          Stored
                        </Badge>
                      )}
                      <Badge variant={doc.scope === 'department_private' ? 'warning' : 'neutral'}>
                        {doc.scope === 'department_private' ? 'Dept Private' : 'Company Shared'}
                      </Badge>
                      <Badge variant="success">
                        <CheckCircle2 className="h-3 w-3" />
                        {doc.chunk_count} {doc.chunk_count === 1 ? 'chunk' : 'chunks'}
                      </Badge>
                    </div>
                  </div>
                </CardHeader>
                <CardContent>
                  <p className="line-clamp-3 text-xs leading-relaxed text-[var(--text-muted)]">
                    {doc.preview || 'No preview available'}
                  </p>
                </CardContent>
              </div>

              <div className="flex items-center justify-between border-t border-[var(--border)] px-5 pb-4 pt-3 text-xs text-[var(--text-subtle)]">
                <span>Indexed {new Date(doc.created_at).toLocaleDateString()}</span>
                {(doc.scope === 'company_shared'
                  ? isCompanyAdmin
                  : isCompanyAdmin ||
                    writableDepartments.some((d) => d.id === doc.department_id)) && (
                  <Button
                    type="button"
                    variant="ghost"
                    size="sm"
                    onClick={() => setConfirmDelete(doc)}
                  >
                    <Trash2 className="h-3.5 w-3.5 text-[var(--danger)]" />
                    Delete
                  </Button>
                )}
              </div>
            </Card>
          ))}
        </div>
      )}

      <Dialog
        open={formOpen}
        onOpenChange={setFormOpen}
        title="Upload or Index Knowledge Document"
        description="Files are stored in Supabase Storage (knowledge-docs), chunked, and embedded for RAG retrieval."
      >
        <form onSubmit={handleSubmit} className="space-y-4">
          {formError && <Alert kind="error">{formError}</Alert>}
          <div className="grid grid-cols-2 gap-2 rounded-[var(--radius-md)] border border-[var(--border)] bg-[var(--surface-muted)] p-1">
            <button
              type="button"
              onClick={() => {
                setInputMode('file');
                setFormError(null);
              }}
              className={`flex items-center justify-center gap-1.5 rounded-[var(--radius-sm)] px-3 py-1.5 text-xs font-medium transition ${
                inputMode === 'file'
                  ? 'bg-[var(--surface)] text-[var(--text)] shadow-[var(--shadow-xs)]'
                  : 'text-[var(--text-muted)] hover:text-[var(--text)]'
              }`}
            >
              <Upload className="h-3.5 w-3.5" />
              Upload File (.pdf, .docx, .txt, .md)
            </button>
            <button
              type="button"
              onClick={() => {
                setInputMode('text');
                setFormError(null);
              }}
              className={`flex items-center justify-center gap-1.5 rounded-[var(--radius-sm)] px-3 py-1.5 text-xs font-medium transition ${
                inputMode === 'text'
                  ? 'bg-[var(--surface)] text-[var(--text)] shadow-[var(--shadow-xs)]'
                  : 'text-[var(--text-muted)] hover:text-[var(--text)]'
              }`}
            >
              <FileText className="h-3.5 w-3.5" />
              Paste Text / SOP
            </button>
          </div>

          {inputMode === 'file' && (
            <div className="space-y-1.5">
              <label
                htmlFor="kb-file-upload"
                className="block text-xs font-medium text-[var(--text-muted)]"
              >
                Document File (.pdf, .docx, .txt, .md — max 10 MB)
              </label>
              <input
                id="kb-file-upload"
                type="file"
                accept=".pdf,.docx,.txt,.md,application/pdf,application/vnd.openxmlformats-officedocument.wordprocessingml.document,text/plain,text/markdown"
                onChange={(e) => {
                  const file = e.target.files?.[0] ?? null;
                  setSelectedFile(file);
                  if (file && !title.trim()) {
                    const defaultName = file.name.replace(/\.[^/.]+$/, '').replace(/[_-]+/g, ' ');
                    setTitle(defaultName);
                  }
                }}
                className="block w-full rounded-[var(--radius-md)] border border-dashed border-[var(--border)] bg-[var(--surface)] px-3 py-2.5 text-xs text-[var(--text)] file:mr-3 file:rounded-[var(--radius-sm)] file:border-0 file:bg-[var(--primary)]/10 file:px-3 file:py-1 file:text-xs file:font-medium file:text-[var(--primary)] hover:border-[var(--primary)]"
              />
              {selectedFile && (
                <p className="text-xs text-[var(--text-subtle)]">
                  Selected: <span className="font-medium text-[var(--text)]">{selectedFile.name}</span> (
                  {(selectedFile.size / 1024).toFixed(1)} KB)
                </p>
              )}
            </div>
          )}

          <Input
            label={inputMode === 'file' ? 'Document Title (auto-filled from filename)' : 'Document Title'}
            required={inputMode === 'text'}
            value={title}
            onChange={(e) => setTitle(e.target.value)}
            placeholder="e.g., Billing Refund & Escalation Policy"
          />
          <Input
            label="Reference URL (Optional)"
            type="url"
            value={sourceUrl}
            onChange={(e) => setSourceUrl(e.target.value)}
            placeholder="https://internal.company.com/sop/billing"
          />
          <Select
            label="Visibility Scope"
            value={scope}
            onChange={(e) => setScope(e.target.value as 'company_shared' | 'department_private')}
          >
            {isCompanyAdmin && (
              <option value="company_shared">Company Shared (all departments)</option>
            )}
            <option value="department_private">Department Private</option>
          </Select>
          {scope === 'department_private' && (
            <Select
              label="Department"
              required
              value={departmentId}
              onChange={(e) => setDepartmentId(e.target.value)}
            >
              <option value="">Select department...</option>
              {departments.map((d) => (
                <option key={d.id} value={d.id}>
                  {d.name}
                </option>
              ))}
            </Select>
          )}
          {inputMode === 'text' && (
            <div className="space-y-1.5">
              <label
                htmlFor="kb-sop-content"
                className="block text-xs font-medium text-[var(--text-muted)]"
              >
                SOP Content / Guidelines
              </label>
              <textarea
                id="kb-sop-content"
                rows={5}
                required
                value={content}
                onChange={(e) => setContent(e.target.value)}
                placeholder="Paste standard operating procedures, SLA rules, or refund policies here..."
                className="block w-full rounded-[var(--radius-md)] border border-[var(--border)] bg-[var(--surface)] px-3 py-2 text-sm text-[var(--text)] placeholder:text-[var(--text-subtle)] shadow-[var(--shadow-xs)] focus:border-[var(--primary)] focus:ring-2 focus:ring-[var(--primary)]/20 focus:outline-none"
              />
            </div>
          )}
          <div className="flex justify-end gap-2 pt-2">
            <Button type="button" variant="ghost" size="sm" onClick={() => setFormOpen(false)}>
              Cancel
            </Button>
            <Button
              type="submit"
              size="sm"
              loading={createMut.isPending || uploadMut.isPending}
            >
              {inputMode === 'file' ? 'Upload & Index Document' : 'Save & Index Chunks'}
            </Button>
          </div>
        </form>
      </Dialog>

      <ConfirmDialog
        open={Boolean(confirmDelete)}
        onOpenChange={(open) => {
          if (!open) setConfirmDelete(null);
        }}
        title="Delete knowledge document"
        description={
          confirmDelete
            ? `Delete "${confirmDelete.title}"? Workflows using Retrieve will no longer see these chunks.`
            : ''
        }
        confirmLabel="Delete"
        variant="danger"
        loading={deleteMut.isPending}
        onConfirm={() => {
          if (confirmDelete) deleteMut.mutate(confirmDelete.id);
        }}
      />
    </div>
  );
}
