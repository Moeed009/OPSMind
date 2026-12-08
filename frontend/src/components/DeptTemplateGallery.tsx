import { useState } from 'react';
import { AlertTriangle, CheckCircle2, Sparkles } from 'lucide-react';
import { getErrorMessage } from '../lib/api';
import {
  useDeptWorkflowTemplates,
  useUseDeptWorkflowTemplate,
  type DeptWorkflowOut,
} from '../lib/deptWorkflowsApi';
import { formatProvider } from '../lib/providers';
import { Badge, Button, Card, EmptyState, ErrorState, Skeleton, useToast } from './kit';

export interface DeptTemplateGalleryProps {
  departmentId: string;
  canUse: boolean;
  onUsed: (workflow: DeptWorkflowOut) => void;
}

export function DeptTemplateGallery({ departmentId, canUse, onUsed }: DeptTemplateGalleryProps) {
  const { toast } = useToast();
  const [includeAll, setIncludeAll] = useState(false);
  const [usingKey, setUsingKey] = useState<string | null>(null);
  const templatesQuery = useDeptWorkflowTemplates(departmentId, includeAll);
  const useTemplate = useUseDeptWorkflowTemplate(departmentId);

  if (templatesQuery.isLoading) {
    return (
      <div className="grid gap-4 md:grid-cols-2">
        <Skeleton className="h-36 w-full" />
        <Skeleton className="h-36 w-full" />
      </div>
    );
  }

  if (templatesQuery.isError) {
    return (
      <ErrorState
        title="Could not load workflow templates"
        message={getErrorMessage(templatesQuery.error)}
        onRetry={() => void templatesQuery.refetch()}
      />
    );
  }

  const templates = templatesQuery.data ?? [];
  if (templates.length === 0) {
    return (
      <EmptyState
        icon={Sparkles}
        title="No templates for this department type"
        description="Create a custom workflow from scratch with New workflow."
      />
    );
  }

  async function handleUse(key: string) {
    setUsingKey(key);
    try {
      const wf = await useTemplate.mutateAsync(key);
      toast({
        variant: 'success',
        title: 'Draft workflow created',
        description: `Created "${wf.name}" from template.`,
      });
      onUsed(wf);
    } catch (err) {
      toast({
        variant: 'danger',
        title: 'Could not use template',
        description: getErrorMessage(err),
      });
    } finally {
      setUsingKey(null);
    }
  }

  return (
    <div className="space-y-4">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <p className="text-[13px] text-[var(--text-muted)]">
          {templates.length} {templates.length === 1 ? 'template' : 'templates'}
          {includeAll ? ' across all departments' : ' for this department'}
        </p>
        <Button type="button" size="sm" variant="secondary" onClick={() => setIncludeAll((v) => !v)}>
          {includeAll ? 'This department only' : 'Show all templates'}
        </Button>
      </div>
      <div className="grid gap-4 md:grid-cols-2 xl:grid-cols-3">
        {templates.map((tpl) => (
          <Card key={tpl.key} className="flex flex-col">
            <div className="flex-1 p-5">
              <div className="flex items-start justify-between gap-3">
                <h3 className="text-sm font-semibold text-[var(--text)]">{tpl.name}</h3>
                <Badge variant={tpl.ready ? 'success' : 'warning'} className="shrink-0">
                  {tpl.ready ? 'Ready' : 'Connector needed'}
                </Badge>
              </div>
              <p className="mt-0.5 text-xs capitalize text-[var(--text-subtle)]">{tpl.department_type}</p>
              <p className="mt-3 text-[13px] leading-relaxed text-[var(--text-muted)]">
                {tpl.description}
              </p>
              {tpl.connector_status.length > 0 && (
                <ul className="mt-4 space-y-1.5 text-[13px] text-[var(--text-muted)]">
                  {tpl.connector_status.map((cs) => (
                    <li key={cs.provider} className="flex items-center gap-2">
                      {cs.connected ? (
                        <CheckCircle2 className="h-4 w-4 shrink-0 text-[var(--success)]" />
                      ) : (
                        <AlertTriangle className="h-4 w-4 shrink-0 text-[var(--warning)]" />
                      )}
                      <span>{`${formatProvider(cs.provider)}: ${cs.connected ? 'connected' : 'not ready'}`}</span>
                    </li>
                  ))}
                </ul>
              )}
            </div>
            {canUse && (
              <div className="border-t border-[var(--border)] px-5 py-3">
                <Button
                  type="button"
                  size="sm"
                  variant="secondary"
                  className="w-full"
                  loading={usingKey === tpl.key}
                  onClick={() => void handleUse(tpl.key)}
                >
                  Use template
                </Button>
              </div>
            )}
          </Card>
        ))}
      </div>
    </div>
  );
}
