import { memo } from 'react';
import { Handle, Position, type NodeProps } from '@xyflow/react';
import { AlertTriangle, Bot } from 'lucide-react';
import { runTone, statusLabel } from '../lib/runStatus';
import { stepMeta } from '../lib/workflowSteps';
import { StatusDot } from './kit';

const HANDLE =
  '!z-10 !h-3 !w-3 !rounded-full !border-2 !border-[var(--surface)] transition-transform hover:!scale-125 cursor-crosshair';

function getNodeSubtitle(type: string, data: Record<string, unknown>): string | null {
  const config = (data.config as Record<string, unknown> | undefined) ?? data;
  if (type === 'action' && typeof config.action === 'string' && config.action) {
    return config.action;
  }
  if (type === 'condition' && typeof config.expression === 'string' && config.expression) {
    return config.expression;
  }
  if (type === 'approval') {
    if (typeof config.title === 'string' && config.title) return config.title;
    if (typeof config.role === 'string' && config.role) return `role: ${config.role}`;
  }
  if (
    (type === 'ai' || type === 'classify' || type === 'extract' || type === 'retrieve' || type === 'agent') &&
    typeof config.task === 'string' &&
    config.task
  ) {
    return config.task;
  }
  return null;
}

export const CustomWorkflowNode = memo(({ data, selected }: NodeProps) => {
  const type = String(data.type || 'agent');
  const meta = stepMeta(type);
  const Icon = meta?.icon ?? Bot;
  const isTrigger = type === 'trigger';
  const isCondition = type === 'condition';
  const subtitle = getNodeSubtitle(type, data as Record<string, unknown>);
  const issueCount = typeof data.issueCount === 'number' ? data.issueCount : 0;
  const runStatus = typeof data.runStatus === 'string' ? data.runStatus : null;
  const highlighted = selected || Boolean(data.inspected);

  return (
    <div
      className={`relative w-60 select-none rounded-[var(--radius-lg)] border bg-[var(--surface)] transition-[border-color,box-shadow] duration-150 ${
        highlighted
          ? 'border-[var(--primary)] shadow-[var(--shadow-md)] ring-[3px] ring-[var(--primary-glow)]'
          : issueCount > 0
            ? 'border-[var(--warning)] shadow-[var(--shadow-sm)]'
            : 'border-[var(--border-hover)] shadow-[var(--shadow-sm)] hover:shadow-[var(--shadow-md)]'
      }`}
    >
      {!isTrigger && (
        <Handle
          type="target"
          position={Position.Left}
          className={`${HANDLE} !-left-1.5 !bg-[var(--text-subtle)]`}
        />
      )}

      <div className="flex items-start gap-3 p-3">
        <div
          className={`flex h-9 w-9 shrink-0 items-center justify-center rounded-[var(--radius-lg)] ${
            meta?.tone ?? 'bg-[var(--surface-muted)] text-[var(--text-muted)]'
          }`}
        >
          <Icon className="h-[18px] w-[18px]" />
        </div>

        <div className="min-w-0 flex-1">
          <div className="flex items-center justify-between gap-2 text-xs text-[var(--text-subtle)]">
            {meta?.label ?? type}
            {issueCount > 0 && (
              <span
                className="text-[var(--warning)]"
                title={`${issueCount} ${issueCount === 1 ? 'issue' : 'issues'} to fix`}
              >
                <AlertTriangle className="h-3.5 w-3.5" aria-label={`${issueCount} to fix`} />
              </span>
            )}
          </div>
          <div className="truncate font-display text-[13.5px] font-semibold text-[var(--text)]">
            {String(data.label || 'Step')}
          </div>
          {subtitle && (
            <div className="mt-1 truncate font-mono text-[11px] text-[var(--text-muted)]">
              {subtitle}
            </div>
          )}
        </div>
      </div>

      {runStatus && (
        <div className="flex items-center gap-1.5 border-t border-[var(--border)] px-3 py-1.5 text-xs text-[var(--text-muted)]">
          <StatusDot tone={runTone(runStatus)} pulse={runStatus === 'running'} />
          {statusLabel(runStatus)}
        </div>
      )}

      {isCondition ? (
        <>
          <div className="space-y-1 border-t border-[var(--border)] px-3 py-2 text-right text-xs text-[var(--text-muted)]">
            <div className="relative flex h-5 items-center justify-end">
              True
              <Handle
                id="true"
                type="source"
                position={Position.Right}
                className={`${HANDLE} !-right-[18px] !bg-[var(--success)]`}
              />
            </div>
            <div className="relative flex h-5 items-center justify-end">
              False
              <Handle
                id="false"
                type="source"
                position={Position.Right}
                className={`${HANDLE} !-right-[18px] !bg-[var(--danger)]`}
              />
            </div>
          </div>
        </>
      ) : (
        <Handle
          type="source"
          position={Position.Right}
          className={`${HANDLE} !-right-1.5 !bg-[var(--primary)]`}
        />
      )}
    </div>
  );
});
