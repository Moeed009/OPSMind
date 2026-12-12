import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { api } from './api';

export interface PlatformPublishEntry {
  status?: 'publishing' | 'published' | string;
  post_id?: string | null;
  published_at?: string | null;
  claimed_at?: string | null;
  claim_expires_at?: string | null;
  run_id?: string | null;
  reconciled?: boolean;
}

export interface PlatformValidationEntry {
  valid: boolean;
  errors: string[];
  warnings: string[];
}

export interface SocialVideoOut {
  id: string;
  department_id: string;
  filename: string;
  mime_type: string;
  size_bytes: number;
  duration_seconds: number;
  width: number;
  height: number;
  video_codec: string;
  audio_codec: string | null;
  aspect_ratio_warning: string | null;
  platform_warnings: Record<string, string>;
  platform_validation: Record<string, PlatformValidationEntry>;
  status: 'ready' | 'failed' | 'deleted' | string;
  is_published: boolean;
  published_platforms: Record<string, PlatformPublishEntry>;
  last_published_at: string | null;
  created_at: string;
}

export interface SocialVideoPreviewUrlOut {
  url: string;
  expires_in: number;
}

export type PlatformStateKind = 'published' | 'publishing' | 'claim_expired';

export interface PlatformPublishStatusItem {
  platform: string;
  kind: PlatformStateKind;
  label: string;
  detail: string | null;
  postId: string | null;
}

export interface SocialVideoOperatorStatus {
  overall: 'queued' | 'publishing' | 'claim_expired' | 'published';
  label: string;
  platforms: PlatformPublishStatusItem[];
}

export function getSocialVideoPublishState(
  video: Pick<SocialVideoOut, 'published_platforms'>,
  nowMs: number = Date.now(),
): SocialVideoOperatorStatus {
  const entries = Object.entries(video.published_platforms ?? {});
  if (entries.length === 0) {
    return {
      overall: 'queued',
      label: 'Queued (unpublished)',
      platforms: [],
    };
  }

  const platforms: PlatformPublishStatusItem[] = entries.map(([platform, raw]) => {
    const entry = (raw ?? {}) as PlatformPublishEntry;
    const platLabel = platform === 'facebook' ? 'Facebook' : platform === 'instagram' ? 'Instagram' : platform;

    if (entry.status === 'publishing') {
      const expMs = entry.claim_expires_at ? Date.parse(entry.claim_expires_at) : Number.NaN;
      const isActive = !Number.isNaN(expMs) && expMs > nowMs;
      if (isActive) {
        return {
          platform,
          kind: 'publishing',
          label: `${platLabel}: Publishing...`,
          detail: 'Publish is currently in progress.',
          postId: null,
        };
      }
      return {
        platform,
        kind: 'claim_expired',
        label: `${platLabel}: Publish unconfirmed (claim expired)`,
        detail: `Verify on ${platLabel} whether the post went live before retrying with force republish.`,
        postId: null,
      };
    }

    return {
      platform,
      kind: 'published',
      label: `${platLabel}: Published`,
      detail: entry.published_at ? new Date(entry.published_at).toLocaleString() : null,
      postId: entry.post_id ?? null,
    };
  });

  if (platforms.some((p) => p.kind === 'claim_expired')) {
    return {
      overall: 'claim_expired',
      label: 'Publish unconfirmed (claim expired)',
      platforms,
    };
  }
  if (platforms.some((p) => p.kind === 'publishing')) {
    return {
      overall: 'publishing',
      label: 'Publishing...',
      platforms,
    };
  }
  return {
    overall: 'published',
    label: 'Published',
    platforms,
  };
}

export function formatBytes(bytes: number): string {
  if (bytes < 1024) return `${bytes} B`;
  if (bytes < 1024 * 1024) return `${(bytes / 1024).toFixed(1)} KB`;
  return `${(bytes / (1024 * 1024)).toFixed(1)} MB`;
}

export function formatVideoDuration(seconds: number): string {
  if (!Number.isFinite(seconds) || seconds <= 0) return '0s';
  if (seconds < 60) return `${seconds.toFixed(1)}s`;
  const mins = Math.floor(seconds / 60);
  const rem = Math.round(seconds % 60);
  return `${mins}m ${rem}s`;
}

export function useSocialVideos(departmentId: string, enabled = true) {
  return useQuery({
    queryKey: ['departments', departmentId, 'social-videos'],
    queryFn: () => api<SocialVideoOut[]>(`/departments/${departmentId}/social-videos`),
    enabled: Boolean(departmentId) && enabled,
  });
}

export function useUploadSocialVideo(departmentId: string) {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: (file: File) => {
      const form = new FormData();
      form.append('file', file);
      return api<SocialVideoOut>(`/departments/${departmentId}/social-videos`, {
        method: 'POST',
        body: form,
      });
    },
    onSuccess: () => {
      void qc.invalidateQueries({ queryKey: ['departments', departmentId, 'social-videos'] });
    },
  });
}

export function useDeleteSocialVideo(departmentId: string) {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: (videoId: string) =>
      api<void>(`/departments/${departmentId}/social-videos/${videoId}`, {
        method: 'DELETE',
      }),
    onSuccess: () => {
      void qc.invalidateQueries({ queryKey: ['departments', departmentId, 'social-videos'] });
    },
  });
}

export function fetchSocialVideoPreviewUrl(
  departmentId: string,
  videoId: string,
): Promise<SocialVideoPreviewUrlOut> {
  return api<SocialVideoPreviewUrlOut>(
    `/departments/${departmentId}/social-videos/${videoId}/preview-url`,
  );
}
