import { useRef, useState } from 'react';
import { AlertTriangle, Film, Play, Trash2, Upload } from 'lucide-react';
import { getErrorMessage } from '../lib/api';
import {
  fetchSocialVideoPreviewUrl,
  formatBytes,
  formatVideoDuration,
  getSocialVideoPublishState,
  useDeleteSocialVideo,
  useSocialVideos,
  useUploadSocialVideo,
  type SocialVideoOut,
} from '../lib/socialVideosApi';
import {
  Alert,
  Badge,
  Button,
  Card,
  ConfirmDialog,
  Dialog,
  EmptyState,
  ErrorState,
  PanelHeader,
  Skeleton,
  useToast,
} from './kit';

export interface SocialVideosPanelProps {
  departmentId: string;
  canWrite: boolean;
}

export function SocialVideosPanel({ departmentId, canWrite }: SocialVideosPanelProps) {
  const { toast } = useToast();
  const fileInputRef = useRef<HTMLInputElement | null>(null);
  const { data: videos, isLoading, error, refetch } = useSocialVideos(departmentId);
  const uploadMutation = useUploadSocialVideo(departmentId);
  const deleteMutation = useDeleteSocialVideo(departmentId);

  const [uploadError, setUploadError] = useState<string | null>(null);
  const [isDragging, setIsDragging] = useState(false);
  const [statusFilter, setStatusFilter] = useState<'all' | 'queued' | 'published' | 'attention'>('all');
  const [deleteTarget, setDeleteTarget] = useState<SocialVideoOut | null>(null);
  const [previewTarget, setPreviewTarget] = useState<SocialVideoOut | null>(null);
  const [previewUrl, setPreviewUrl] = useState<string | null>(null);
  const [previewLoading, setPreviewLoading] = useState(false);
  const [previewError, setPreviewError] = useState<string | null>(null);

  const handleFileSelected = async (file: File | undefined) => {
    if (!file) return;
    setUploadError(null);
    try {
      const created = await uploadMutation.mutateAsync(file);
      toast({
        title: 'Video uploaded',
        description: `${created.filename} (${created.width}x${created.height}, ${formatVideoDuration(created.duration_seconds)}) is ready for workflows.`,
        variant: 'success',
      });
    } catch (err) {
      const msg = getErrorMessage(err);
      setUploadError(msg);
      toast({ title: 'Upload failed', description: msg, variant: 'danger' });
    } finally {
      if (fileInputRef.current) fileInputRef.current.value = '';
    }
  };

  const openPreview = async (video: SocialVideoOut) => {
    setPreviewTarget(video);
    setPreviewUrl(null);
    setPreviewError(null);
    setPreviewLoading(true);
    try {
      const res = await fetchSocialVideoPreviewUrl(departmentId, video.id);
      setPreviewUrl(res.url);
    } catch (err) {
      setPreviewError(getErrorMessage(err));
    } finally {
      setPreviewLoading(false);
    }
  };

  const closePreview = () => {
    setPreviewTarget(null);
    setPreviewUrl(null);
    setPreviewError(null);
  };

  const confirmDelete = async () => {
    if (!deleteTarget) return;
    try {
      await deleteMutation.mutateAsync(deleteTarget.id);
      toast({
        title: 'Video deleted',
        description: `${deleteTarget.filename} was removed from the queue.`,
        variant: 'success',
      });
      setDeleteTarget(null);
    } catch (err) {
      toast({
        title: 'Delete failed',
        description: getErrorMessage(err),
        variant: 'danger',
      });
    }
  };

  if (isLoading) {
    return (
      <div className="space-y-3">
        <Skeleton className="h-24 w-full" />
        <Skeleton className="h-32 w-full" />
      </div>
    );
  }

  if (error) {
    return (
      <ErrorState
        title="Could not load social videos"
        message={getErrorMessage(error)}
        onRetry={() => void refetch()}
      />
    );
  }

  const items = videos ?? [];
  const enriched = items.map((video) => {
    const pubState = getSocialVideoPublishState(video);
    const hasWarnings = Object.keys(video.platform_warnings ?? {}).length > 0;
    const needsAttention = pubState.overall === 'claim_expired' || hasWarnings;
    return { video, pubState, needsAttention };
  });
  const queuedCount = enriched.filter((e) => e.pubState.overall === 'queued').length;
  const publishedCount = enriched.filter((e) => e.pubState.overall === 'published').length;
  const attentionCount = enriched.filter((e) => e.needsAttention).length;
  const filtered = enriched.filter((e) => {
    if (statusFilter === 'queued') return e.pubState.overall === 'queued';
    if (statusFilter === 'published') return e.pubState.overall === 'published';
    if (statusFilter === 'attention') return e.needsAttention;
    return true;
  });

  return (
    <div className="space-y-4">
      <Card className="overflow-hidden">
        <PanelHeader
          title="Uploaded Videos (Facebook & Instagram Reels)"
          count={items.length}
          action={
            canWrite ? (
              <div>
                <input
                  ref={fileInputRef}
                  type="file"
                  accept="video/mp4,.mp4"
                  className="hidden"
                  onChange={(e) => void handleFileSelected(e.target.files?.[0])}
                />
                <Button
                  size="sm"
                  loading={uploadMutation.isPending}
                  onClick={() => fileInputRef.current?.click()}
                >
                  <Upload className="h-4 w-4" />
                  Upload MP4
                </Button>
              </div>
            ) : undefined
          }
        />

        <div className="space-y-4 px-4 py-4 sm:px-5">
          {canWrite && (
            <div
              onDragOver={(e) => {
                e.preventDefault();
                setIsDragging(true);
              }}
              onDragLeave={() => setIsDragging(false)}
              onDrop={(e) => {
                e.preventDefault();
                setIsDragging(false);
                const dropped = e.dataTransfer.files?.[0];
                if (dropped) void handleFileSelected(dropped);
              }}
              onClick={() => fileInputRef.current?.click()}
              className={`flex cursor-pointer flex-col items-center justify-center gap-1.5 rounded-[var(--radius-lg)] border border-dashed px-4 py-5 text-center transition-colors ${
                isDragging
                  ? 'border-[var(--primary)] bg-[var(--primary)]/10'
                  : 'border-[var(--border)] bg-[var(--surface-muted)]/40 hover:border-[var(--primary)]/60'
              }`}
            >
              <Upload className="h-5 w-5 text-[var(--primary)]" />
              <p className="text-xs font-medium text-[var(--text)]">
                {uploadMutation.isPending
                  ? 'Uploading & validating MP4...'
                  : 'Drag & drop an MP4 here, or click to browse'}
              </p>
              <p className="text-[11px] text-[var(--text-muted)]">
                H.264 + AAC MP4 only · 9:16 vertical recommended for Instagram Reels · iPhone:
                Settings &rarr; Camera &rarr; Formats &rarr; Most Compatible
              </p>
            </div>
          )}

          {items.length > 0 && (
            <div className="flex flex-wrap items-center justify-between gap-2">
              <div className="flex flex-wrap items-center gap-1.5">
                {(
                  [
                    ['all', `All (${items.length})`],
                    ['queued', `Queued (${queuedCount})`],
                    ['published', `Published (${publishedCount})`],
                    ['attention', `Needs attention (${attentionCount})`],
                  ] as const
                ).map(([key, label]) => (
                  <button
                    key={key}
                    type="button"
                    onClick={() => setStatusFilter(key)}
                    className={`cursor-pointer rounded-full px-2.5 py-1 text-xs font-medium transition-colors ${
                      statusFilter === key
                        ? 'bg-[var(--primary)] text-white'
                        : 'bg-[var(--surface-muted)] text-[var(--text-muted)] hover:text-[var(--text)]'
                    }`}
                  >
                    {label}
                  </button>
                ))}
              </div>
              <span className="text-[11px] text-[var(--text-subtle)]">
                FIFO queue publishes 1 unpublished video per scheduled run
              </span>
            </div>
          )}

          {uploadError && <Alert kind="error">{uploadError}</Alert>}

          {items.length === 0 ? (
            <EmptyState
              icon={Film}
              title="No uploaded videos yet"
              description="Upload an H.264/AAC MP4 here, then select 'Uploaded MP4' on your Facebook or Instagram workflow action node."
              action={
                canWrite ? (
                  <Button
                    size="sm"
                    variant="secondary"
                    loading={uploadMutation.isPending}
                    onClick={() => fileInputRef.current?.click()}
                  >
                    <Upload className="h-4 w-4" />
                    Upload first MP4
                  </Button>
                ) : undefined
              }
            />
          ) : filtered.length === 0 ? (
            <p className="py-6 text-center text-xs text-[var(--text-muted)]">
              No videos match this filter.
            </p>
          ) : (
            <div className="divide-y divide-[var(--border)] rounded-[var(--radius-lg)] border border-[var(--border)]">
              {filtered.map(({ video, pubState }) => {
                const warningMessages = Object.values(video.platform_warnings ?? {});
                const fbVal = video.platform_validation?.facebook;
                const igVal = video.platform_validation?.instagram;
                const overallVariant =
                  pubState.overall === 'published'
                    ? 'success'
                    : pubState.overall === 'publishing'
                      ? 'warning'
                      : pubState.overall === 'claim_expired'
                        ? 'danger'
                        : 'neutral';

                return (
                  <div
                    key={video.id}
                    className="flex flex-col gap-3 p-4 sm:flex-row sm:items-start sm:justify-between"
                  >
                    <div className="min-w-0 flex-1 space-y-2">
                      <div className="flex flex-wrap items-center gap-2">
                        <Film className="h-4 w-4 shrink-0 text-[var(--text-subtle)]" />
                        <span className="truncate text-sm font-medium text-[var(--text)]">
                          {video.filename}
                        </span>
                        <Badge variant={overallVariant}>{pubState.label}</Badge>
                        {fbVal && (
                          <Badge variant={fbVal.valid ? 'success' : 'danger'}>
                            FB: {fbVal.valid ? 'Ready' : 'Invalid'}
                          </Badge>
                        )}
                        {igVal && (
                          <Badge variant={igVal.valid ? 'success' : 'danger'}>
                            IG: {igVal.valid ? 'Ready' : 'Invalid'}
                          </Badge>
                        )}
                      </div>

                      <div className="flex flex-wrap items-center gap-x-3 gap-y-1 text-xs text-[var(--text-muted)]">
                        <span>
                          {video.width}&times;{video.height}
                        </span>
                        <span>{formatVideoDuration(video.duration_seconds)}</span>
                        <span>{formatBytes(video.size_bytes)}</span>
                        <span className="font-mono">
                          {video.video_codec}
                          {video.audio_codec ? `/${video.audio_codec}` : ' (silent)'}
                        </span>
                        <span>Uploaded {new Date(video.created_at).toLocaleDateString()}</span>
                      </div>

                      {pubState.platforms.length > 0 && (
                        <div className="flex flex-wrap gap-1.5">
                          {pubState.platforms.map((p) => (
                            <Badge
                              key={p.platform}
                              variant={
                                p.kind === 'published'
                                  ? 'success'
                                  : p.kind === 'publishing'
                                    ? 'warning'
                                    : 'danger'
                              }
                            >
                              {p.label}
                            </Badge>
                          ))}
                        </div>
                      )}

                      {pubState.platforms
                        .filter((p) => p.kind === 'claim_expired' && p.detail)
                        .map((p) => (
                          <div
                            key={`${p.platform}-expired`}
                            className="flex items-start gap-1.5 rounded-[var(--radius-md)] border border-[var(--danger)]/30 bg-[var(--danger)]/5 px-2.5 py-1.5 text-xs text-[var(--danger)]"
                          >
                            <AlertTriangle className="mt-0.5 h-3.5 w-3.5 shrink-0" />
                            <span>{p.detail}</span>
                          </div>
                        ))}

                      {warningMessages.length > 0 && (
                        <div className="space-y-1">
                          {warningMessages.map((msg, idx) => (
                            <div
                              key={idx}
                              className="flex items-start gap-1.5 rounded-[var(--radius-md)] bg-[var(--warning)]/10 px-2.5 py-1.5 text-xs text-[var(--warning-text,var(--text))]"
                            >
                              <AlertTriangle className="mt-0.5 h-3.5 w-3.5 shrink-0 text-[var(--warning)]" />
                              <span>{msg}</span>
                            </div>
                          ))}
                        </div>
                      )}
                    </div>

                    <div className="flex shrink-0 items-center gap-2">
                      <Button size="sm" variant="secondary" onClick={() => void openPreview(video)}>
                        <Play className="h-3.5 w-3.5" />
                        Preview
                      </Button>
                      {canWrite && (
                        <Button
                          size="sm"
                          variant="ghost"
                          aria-label={`Delete ${video.filename}`}
                          onClick={() => setDeleteTarget(video)}
                        >
                          <Trash2 className="h-4 w-4 text-[var(--danger)]" />
                        </Button>
                      )}
                    </div>
                  </div>
                );
              })}
            </div>
          )}
        </div>
      </Card>

      <Dialog
        open={Boolean(previewTarget)}
        onOpenChange={(open) => {
          if (!open) closePreview();
        }}
        title={previewTarget?.filename ?? 'Video preview'}
        description={
          previewTarget
            ? `${previewTarget.width}x${previewTarget.height} · ${formatVideoDuration(previewTarget.duration_seconds)} · ${formatBytes(previewTarget.size_bytes)}`
            : undefined
        }
      >
        <div className="space-y-3">
          {previewLoading && <Skeleton className="h-64 w-full" />}
          {previewError && <Alert kind="error">{previewError}</Alert>}
          {previewUrl && (
            <video
              src={previewUrl}
              controls
              playsInline
              className="mx-auto max-h-[60vh] w-full rounded-[var(--radius-lg)] bg-black"
            />
          )}
        </div>
      </Dialog>

      <ConfirmDialog
        open={Boolean(deleteTarget)}
        onOpenChange={(open) => {
          if (!open) setDeleteTarget(null);
        }}
        title="Delete uploaded video?"
        description={
          deleteTarget
            ? `Remove "${deleteTarget.filename}" from Social Marketing? Already-published posts on Facebook or Instagram will not be affected.`
            : ''
        }
        confirmLabel="Delete video"
        variant="danger"
        loading={deleteMutation.isPending}
        onConfirm={() => void confirmDelete()}
      />
    </div>
  );
}
