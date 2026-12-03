import { useState, type FormEvent } from 'react';
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { Building2, ExternalLink, FileText, Globe, Plus, Trash2, Upload } from 'lucide-react';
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
  Button,
  Card,
  ConfirmDialog,
  Dialog,
  EmptyState,
  ErrorState,
  Input,
  PageHeader,
  Segmented,
  Select,
  Skeleton,
  Textarea,
  useToast,
} from '../components/kit';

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
        description: 'Workflows can now search it.',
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
        title: 'File uploaded and indexed',
        description: 'Workflows can now search it.',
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
      setFormError('Select which department can use this document.');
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
        description="Playbooks and SOPs your workflows use to ground AI answers."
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
            {canEdit && (
              <Button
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
                Add document
              </Button>
            )}
          </div>
        }
      />

      {isLoading ? (
        <div className="grid grid-cols-1 gap-4 md:grid-cols-2 xl:grid-cols-3" role="status" aria-label="Loading documents">
          <Skeleton className="h-44 w-full" />
          <Skeleton className="h-44 w-full" />
          <Skeleton className="h-44 w-full" />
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
          title="No documents yet"
          description="Add company SOPs and policies so AI steps answer from your own material."
          action={
            canEdit ? (
              <Button size="sm" onClick={() => setFormOpen(true)}>
                <Plus className="h-4 w-4" />
                Add document
              </Button>
            ) : undefined
          }
        />
      ) : (
        <div className="grid grid-cols-1 gap-4 md:grid-cols-2 xl:grid-cols-3">
          {docs.map((doc) => {
            const isPrivate = doc.scope === 'department_private';
            const ScopeIcon = isPrivate ? Building2 : Globe;
            const departmentName = departments.find((d) => d.id === doc.department_id)?.name;
            const canDelete =
              doc.scope === 'company_shared'
                ? isCompanyAdmin
                : isCompanyAdmin || writableDepartments.some((d) => d.id === doc.department_id);
            return (
              <Card key={doc.id} className="flex flex-col">
                <div className="flex-1 p-5">
                  <div className="flex items-start gap-3">
                    <span className="flex h-9 w-9 shrink-0 items-center justify-center rounded-[var(--radius-lg)] border border-[var(--border)] bg-[var(--surface-muted)] text-[var(--text-muted)]">
                      <FileText className="h-[18px] w-[18px]" />
                    </span>
                    <div className="min-w-0 flex-1">
                      <h3 className="truncate text-sm font-semibold text-[var(--text)]" title={doc.title}>
                        {doc.title}
                      </h3>
                      <p className="mt-0.5 flex items-center gap-1.5 text-xs text-[var(--text-muted)]">
                        <ScopeIcon className="h-3 w-3 shrink-0" />
                        <span className="truncate">
                          {isPrivate ? (departmentName ?? 'Department private') : 'Company shared'}
                        </span>
                      </p>
                    </div>
                    {doc.source_url && /^https?:/i.test(doc.source_url) && (
                      <a
                        href={doc.source_url}
                        target="_blank"
                        rel="noopener noreferrer"
                        aria-label={`Open reference for ${doc.title}`}
                        className="rounded p-1 text-[var(--text-subtle)] hover:text-[var(--text)]"
                      >
                        <ExternalLink className="h-4 w-4" />
                      </a>
                    )}
                  </div>
                  <p className="mt-3 line-clamp-3 text-[13px] leading-relaxed text-[var(--text-muted)]">
                    {doc.preview || 'No preview available'}
                  </p>
                </div>

                <div className="flex min-h-12 items-center justify-between gap-3 border-t border-[var(--border)] px-5 py-2 text-xs text-[var(--text-subtle)]">
                  <span>
                    {[
                      `${doc.chunk_count} ${doc.chunk_count === 1 ? 'chunk' : 'chunks'}`,
                      doc.storage_path ? 'File stored' : null,
                      `Indexed ${new Date(doc.created_at).toLocaleDateString()}`,
                    ]
                      .filter(Boolean)
                      .join(' · ')}
                  </span>
                  {canDelete && (
                    <Button
                      type="button"
                      variant="ghost"
                      size="sm"
                      className="px-2 hover:text-[var(--danger)]"
                      aria-label={`Delete ${doc.title}`}
                      onClick={() => setConfirmDelete(doc)}
                    >
                      <Trash2 className="h-4 w-4" />
                    </Button>
                  )}
                </div>
              </Card>
            );
          })}
        </div>
      )}

      <Dialog
        open={formOpen}
        onOpenChange={setFormOpen}
        title="Add a document"
        description="Documents are stored, split into chunks and indexed for AI steps to search."
      >
        <form onSubmit={handleSubmit} className="space-y-4">
          {formError && <Alert kind="error">{formError}</Alert>}
          <Segmented
            label="Document source"
            className="w-full"
            value={inputMode}
            onChange={(mode) => {
              setInputMode(mode);
              setFormError(null);
            }}
            options={[
              {
                value: 'file',
                label: (
                  <>
                    <Upload className="h-3.5 w-3.5" />
                    Upload file
                  </>
                ),
              },
              {
                value: 'text',
                label: (
                  <>
                    <FileText className="h-3.5 w-3.5" />
                    Paste text
                  </>
                ),
              },
            ]}
          />

          {inputMode === 'file' && (
            <div className="space-y-1.5">
              <label
                htmlFor="kb-file-upload"
                className="block text-[13px] font-medium text-[var(--text)]"
              >
                File (.pdf, .docx, .txt or .md, up to 10 MB)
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
                className="block w-full rounded-[var(--radius-md)] border border-dashed border-[var(--border)] bg-[var(--surface)] px-3 py-4 text-[13px] text-[var(--text)] file:mr-3 file:cursor-pointer file:rounded-[var(--radius-md)] file:border-0 file:bg-[var(--primary-soft)] file:px-3 file:py-1.5 file:text-[13px] file:font-medium file:text-[var(--primary)] hover:border-[var(--primary)]"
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
            label={inputMode === 'file' ? 'Title (filled in from the file name)' : 'Title'}
            required={inputMode === 'text'}
            value={title}
            onChange={(e) => setTitle(e.target.value)}
            placeholder="e.g., Billing Refund & Escalation Policy"
          />
          <Input
            label="Reference URL (optional)"
            type="url"
            value={sourceUrl}
            onChange={(e) => setSourceUrl(e.target.value)}
            placeholder="https://internal.company.com/sop/billing"
          />
          <Select
            label="Who can use it"
            value={scope}
            onChange={(e) => setScope(e.target.value as 'company_shared' | 'department_private')}
          >
            {isCompanyAdmin && (
              <option value="company_shared">All departments</option>
            )}
            <option value="department_private">One department only</option>
          </Select>
          {scope === 'department_private' && (
            <Select
              label="Department"
              required
              value={departmentId}
              onChange={(e) => setDepartmentId(e.target.value)}
            >
              <option value="">Select department</option>
              {departments.map((d) => (
                <option key={d.id} value={d.id}>
                  {d.name}
                </option>
              ))}
            </Select>
          )}
          {inputMode === 'text' && (
            <Textarea
              label="Content"
              rows={6}
              required
              value={content}
              onChange={(e) => setContent(e.target.value)}
              placeholder="Paste standard operating procedures, SLA rules or refund policies"
            />
          )}
          <div className="flex justify-end gap-2 pt-2">
            <Button type="button" variant="secondary" onClick={() => setFormOpen(false)}>
              Cancel
            </Button>
            <Button
              type="submit"
              loading={createMut.isPending || uploadMut.isPending}
            >
              {inputMode === 'file' ? 'Upload and index' : 'Save and index'}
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
