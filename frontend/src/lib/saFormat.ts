import { ApiError, getErrorMessage } from './api';
import type { AiMode, PlatformAlert } from './saTypes';

export const AI_MODE_LABELS: Record<AiMode, string> = {
  default: 'Default (server settings)',
  groq_first: 'Groq first, Gemini as fallback',
  gemini_first: 'Gemini first, Groq as fallback',
  groq_only: 'Groq only',
  gemini_only: 'Gemini only',
  all_off: 'AI off',
};

/**
 * Message for a failed permanent delete. The server answers 422 when the typed confirmation does not
 * match (the admin can fix it and retry) and 409 when the company's state forbids the purge (retention
 * window, not soft-deleted, live subscription), which retyping cannot fix. The two get different wording.
 */
export function purgeErrorMessage(error: unknown): string {
  if (error instanceof ApiError && error.status === 422) {
    return 'The confirmation did not match. Re-type the company slug and the exact phrase, then try again.';
  }
  if (error instanceof ApiError && error.status === 409) {
    return `This company cannot be deleted right now: ${error.message}`;
  }
  return getErrorMessage(error);
}

const dateTimeFmt = new Intl.DateTimeFormat(undefined, { dateStyle: 'medium', timeStyle: 'short' });
const dateFmt = new Intl.DateTimeFormat(undefined, { dateStyle: 'medium' });
const numberFmt = new Intl.NumberFormat();

export function formatDateTime(iso: string | null | undefined): string {
  if (!iso) return '-';
  const d = new Date(iso);
  return Number.isNaN(d.getTime()) ? '-' : dateTimeFmt.format(d);
}

export function formatDate(iso: string | null | undefined): string {
  if (!iso) return '-';
  const d = new Date(iso);
  return Number.isNaN(d.getTime()) ? '-' : dateFmt.format(d);
}

export function formatNumber(value: number | null | undefined): string {
  return numberFmt.format(Number.isFinite(value as number) ? (value as number) : 0);
}

export function formatUsd(value: number | null | undefined): string {
  const n = Number.isFinite(value as number) ? (value as number) : 0;
  return n.toLocaleString(undefined, {
    style: 'currency',
    currency: 'USD',
    minimumFractionDigits: n !== 0 && Math.abs(n) < 1 ? 4 : 2,
    maximumFractionDigits: n !== 0 && Math.abs(n) < 1 ? 4 : 2,
  });
}

export function formatBytes(bytes: number | null | undefined): string {
  let n = Number.isFinite(bytes as number) ? Math.max(0, bytes as number) : 0;
  const units = ['B', 'KB', 'MB', 'GB', 'TB'];
  let i = 0;
  while (n >= 1024 && i < units.length - 1) {
    n /= 1024;
    i += 1;
  }
  return `${i === 0 ? Math.round(n) : n.toFixed(1)} ${units[i]}`;
}

export function formatPercent(ratio: number | null | undefined): string {
  const r = Number.isFinite(ratio as number) ? (ratio as number) : 0;
  return `${(r * 100).toFixed(r > 0 && r < 0.1 ? 1 : 0)}%`;
}

/** "soft_deleted" -> "Soft deleted" */
export function humanize(value: string | null | undefined): string {
  if (!value) return '-';
  const text = value.replace(/[_-]+/g, ' ').trim();
  return text.charAt(0).toUpperCase() + text.slice(1);
}

export interface CompanyActionRule {
  suspend: boolean;
  reactivate: boolean;
  softDelete: boolean;
  restore: boolean;
  permanentDelete: boolean;
}

/** Which lifecycle actions the UI offers per status. The backend remains the authority. */
export function companyActionsFor(status: string): CompanyActionRule {
  return {
    suspend: status === 'active',
    reactivate: status === 'suspended',
    softDelete: status === 'active' || status === 'suspended',
    restore: status === 'soft_deleted',
    permanentDelete: status === 'soft_deleted',
  };
}

/** True when the retention window has elapsed (purge may be accepted by the backend). */
export function isPurgeEligible(purgeEligibleAt: string | null | undefined, now = new Date()): boolean {
  if (!purgeEligibleAt) return false;
  const t = new Date(purgeEligibleAt).getTime();
  return Number.isFinite(t) && t <= now.getTime();
}

export function purgePhrase(slug: string): string {
  return `DELETE ${slug}`;
}

/** Parse a ?page= value; anything missing, non-numeric or below 1 becomes page 1. */
export function parsePage(value: string | null): number {
  const n = Number.parseInt(value ?? '1', 10);
  return Number.isFinite(n) && n >= 1 ? n : 1;
}

export type Tone = 'success' | 'warning' | 'danger' | 'neutral';

const GOOD = new Set(['active', 'succeeded', 'success', 'healthy', 'ok', 'completed', 'processed']);
const WARN = new Set([
  'suspended',
  'degraded',
  'partial',
  'rate_limited',
  'rejected',
  'pending',
  'unconfigured',
  'retrying',
  'incomplete',
  'past_due',
  'paused',
  'needs_review',
  'waiting_approval',
  'waiting_timer',
]);
const BAD = new Set(['soft_deleted', 'failed', 'unhealthy', 'error', 'revoked', 'canceled', 'disabled']);

/** Badge tone for a status string from the platform API. Unknown values are neutral. */
export function toneFor(value: string | null | undefined): Tone {
  const key = (value ?? '').toLowerCase();
  if (GOOD.has(key)) return 'success';
  if (WARN.has(key)) return 'warning';
  if (BAD.has(key)) return 'danger';
  return 'neutral';
}

export const MIN_REASON_LENGTH = 3;

/** A reason is valid when optional, or when required and at least 3 characters after trimming. */
export function isReasonValid(reason: string, required: boolean): boolean {
  return required ? reason.trim().length >= MIN_REASON_LENGTH : true;
}

/** Value of an <input type="datetime-local"> -> ISO string, or undefined when empty or invalid. */
export function localToIso(value: string): string | undefined {
  if (!value) return undefined;
  const d = new Date(value);
  return Number.isNaN(d.getTime()) ? undefined : d.toISOString();
}

const ALERT_LABELS: Record<string, string> = {
  beat_down: 'Scheduler is not running',
  worker_down: 'Background workers are not processing tasks',
  redis_down: 'Redis is unreachable',
  queue_backlog: 'Task queue is backing up',
  run_queued_stuck: 'Runs stuck in queue',
  run_running_stuck: 'Runs stuck while running',
  connector_failing: 'Connections failing for over an hour',
  failure_spike: 'Many runs are failing',
  storage_cleanup_dead: 'File deletions gave up',
  ai_override_active: 'AI override active for over a day',
  login_attack: 'Many failed Super Admin sign-ins',
  refresh_reuse: 'Super Admin session token was replayed',
};

export function alertLabel(kind: string): string {
  return ALERT_LABELS[kind] ?? humanize(kind);
}

export function alertDetail(alert: Pick<PlatformAlert, 'kind' | 'details'>): string {
  const d = alert.details;
  switch (alert.kind) {
    case 'beat_down':
    case 'worker_down':
      return typeof d.last_heartbeat_at === 'string'
        ? `Last heartbeat ${formatDateTime(d.last_heartbeat_at)}.`
        : 'No heartbeat recorded yet.';
    case 'queue_backlog':
      return `${String(d.depth)} tasks waiting.`;
    case 'failure_spike':
      return `${String(d.failed)} of ${String(d.total)} runs failed in the last hour.`;
    case 'ai_override_active':
      return AI_MODE_LABELS[d.mode as AiMode] ?? '';
    default:
      return typeof d.count === 'number' ? `${d.count} affected.` : '';
  }
}
