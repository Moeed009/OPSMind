import { ApiError, getErrorMessage } from './api';
import type { AiMode } from './saTypes';

export const AI_MODE_LABELS: Record<AiMode, string> = {
  default: 'Default (server settings)',
  groq_first: 'Groq first, Gemini as fallback',
  gemini_first: 'Gemini first, Groq as fallback',
  groq_only: 'Groq only',
  gemini_only: 'Gemini only',
  all_off: 'AI off',
};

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

export function companyActionsFor(status: string): CompanyActionRule {
  return {
    suspend: status === 'active',
    reactivate: status === 'suspended',
    softDelete: status === 'active' || status === 'suspended',
    restore: status === 'soft_deleted',
    permanentDelete: status === 'soft_deleted',
  };
}

export function isPurgeEligible(purgeEligibleAt: string | null | undefined, now = new Date()): boolean {
  if (!purgeEligibleAt) return false;
  const t = new Date(purgeEligibleAt).getTime();
  return Number.isFinite(t) && t <= now.getTime();
}

export function purgePhrase(slug: string): string {
  return `DELETE ${slug}`;
}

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

export function toneFor(value: string | null | undefined): Tone {
  const key = (value ?? '').toLowerCase();
  if (GOOD.has(key)) return 'success';
  if (WARN.has(key)) return 'warning';
  if (BAD.has(key)) return 'danger';
  return 'neutral';
}

export const MIN_REASON_LENGTH = 3;

export function isReasonValid(reason: string, required: boolean): boolean {
  return required ? reason.trim().length >= MIN_REASON_LENGTH : true;
}

export function localToIso(value: string): string | undefined {
  if (!value) return undefined;
  const d = new Date(value);
  return Number.isNaN(d.getTime()) ? undefined : d.toISOString();
}
