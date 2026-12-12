import { useState } from 'react';
import {
  actionFields,
  readActionField,
  tidyListText,
  writeActionField,
  type ActionParams,
} from '../lib/actionParams';
import { formatVideoDuration, useSocialVideos } from '../lib/socialVideosApi';
import { Input, Select, Textarea } from './kit';

const SOCIAL_VIDEO_ACTIONS = new Set(['facebook.create_post', 'instagram.create_post']);

export function ActionParamFields({
  action,
  params,
  disabled,
  previousNodeIds,
  departmentId,
  onChange,
}: {
  action: string | undefined;
  params: ActionParams;
  disabled: boolean;
  previousNodeIds: string[];
  departmentId?: string;
  onChange: (params: ActionParams) => void;
}) {
  const fields = actionFields(action);
  const [targetKey, setTargetKey] = useState(
    () => (fields.find((f) => f.kind === 'textarea') ?? fields[0]).key,
  );
  const target = fields.find((f) => f.key === targetKey) ?? fields[0];
  const targetText = readActionField(params, target);

  const isSocialVideoAction = Boolean(action && SOCIAL_VIDEO_ACTIONS.has(action));
  const targetPlatform = action === 'instagram.create_post' ? 'instagram' : 'facebook';
  const videoSource =
    typeof params.video_source === 'string' && params.video_source === 'uploaded'
      ? 'uploaded'
      : 'ai_generated';
  const selectionMode =
    typeof params.selection_mode === 'string' && params.selection_mode === 'specific'
      ? 'specific'
      : params.video_id && !params.selection_mode
        ? 'specific'
        : 'next_unpublished';
  const selectedVideoId = typeof params.video_id === 'string' ? params.video_id : '';

  const videosQuery = useSocialVideos(
    departmentId ?? '',
    isSocialVideoAction && videoSource === 'uploaded' && Boolean(departmentId),
  );
  const readyVideos = (videosQuery.data ?? []).filter((v) => v.status === 'ready');

  const handleVideoSourceChange = (nextSource: string) => {
    const next: ActionParams = { ...params };
    if (nextSource === 'uploaded') {
      next.video_source = 'uploaded';
      if (!next.selection_mode) next.selection_mode = 'next_unpublished';
    } else {
      delete next.video_source;
      delete next.selection_mode;
      delete next.video_id;
    }
    onChange(next);
  };

  const handleSelectionModeChange = (nextMode: string) => {
    const next: ActionParams = { ...params, video_source: 'uploaded', selection_mode: nextMode };
    if (nextMode !== 'specific') {
      delete next.video_id;
    }
    onChange(next);
  };

  const handleVideoIdChange = (nextId: string) => {
    const next: ActionParams = { ...params, video_source: 'uploaded', selection_mode: 'specific' };
    if (nextId) next.video_id = nextId;
    else delete next.video_id;
    onChange(next);
  };

  return (
    <div className="space-y-3">
      {isSocialVideoAction && (
        <div className="space-y-2.5 rounded-[var(--radius-md)] border border-[var(--border)] bg-[var(--surface-muted)]/60 p-3">
          <Select
            label="Video source"
            disabled={disabled}
            value={videoSource}
            onChange={(e) => handleVideoSourceChange(e.target.value)}
            hint={
              videoSource === 'uploaded'
                ? 'Publishes an MP4 uploaded in this department’s Videos tab.'
                : 'Default: generates an AI video reel automatically.'
            }
          >
            <option value="ai_generated">AI-generated (default)</option>
            <option value="uploaded">Uploaded MP4</option>
          </Select>

          {videoSource === 'uploaded' && (
            <>
              <Select
                label="Video selection"
                disabled={disabled}
                value={selectionMode}
                onChange={(e) => handleSelectionModeChange(e.target.value)}
              >
                <option value="next_unpublished">Next unpublished video (FIFO queue)</option>
                <option value="specific">Specific uploaded video</option>
              </Select>

              {selectionMode === 'specific' && (
                <Select
                  label="Uploaded video"
                  disabled={disabled || videosQuery.isLoading}
                  value={selectedVideoId}
                  onChange={(e) => handleVideoIdChange(e.target.value)}
                  hint={
                    readyVideos.length === 0 && !videosQuery.isLoading
                      ? 'No uploaded MP4 videos found. Upload one in the Videos tab first.'
                      : undefined
                  }
                >
                  <option value="">
                    {videosQuery.isLoading ? 'Loading videos...' : 'Select an uploaded MP4'}
                  </option>
                  {readyVideos.map((v) => {
                    const pVal = v.platform_validation?.[targetPlatform];
                    const invalidTag = pVal && pVal.valid === false ? ' [invalid for platform]' : '';
                    return (
                      <option key={v.id} value={v.id}>
                        {v.filename} ({v.width}x{v.height}, {formatVideoDuration(v.duration_seconds)})
                        {invalidTag}
                      </option>
                    );
                  })}
                </Select>
              )}
            </>
          )}
        </div>
      )}

      {fields.map((field) => {
        const value = readActionField(params, field);
        const isList = field.kind === 'list' || field.kind === 'emails';
        const common = {
          label: field.label,
          hint: value === null ? 'Holds structured data that cannot be edited here.' : field.hint,
          placeholder: field.placeholder,
          disabled: disabled || value === null,
          value: value ?? '',
          onFocus: () => setTargetKey(field.key),
          onChange: (e: { target: { value: string } }) =>
            onChange(writeActionField(params, field, e.target.value)),
          onBlur: () => {
            if (!isList || !value) return;
            const tidy = tidyListText(field, value);
            if (tidy !== value) onChange(writeActionField(params, field, tidy));
          },
        };
        return field.kind === 'textarea' ? (
          <Textarea key={field.key} rows={5} {...common} />
        ) : (
          <Input key={field.key} {...common} />
        );
      })}
      {previousNodeIds.length > 0 && (
        <div className="space-y-1.5">
          <span className="block text-xs text-[var(--text-muted)]">
            Insert step output into {target.label}
          </span>
          <div className="flex flex-wrap gap-1.5">
            {previousNodeIds.map((pid) => (
              <button
                key={pid}
                type="button"
                disabled={disabled || targetText === null}
                onClick={() =>
                  onChange(writeActionField(params, target, `${targetText ?? ''}{{${pid}.text}}`))
                }
                className="rounded-[var(--radius-sm)] border border-[var(--border)] bg-[var(--surface-muted)] px-2 py-1 font-mono text-[11px] text-[var(--text)] hover:border-[var(--primary)] cursor-pointer disabled:cursor-not-allowed disabled:opacity-60"
              >
                {`{{${pid}.text}}`}
              </button>
            ))}
          </div>
        </div>
      )}
    </div>
  );
}
