import { useState } from 'react';
import {
  actionFields,
  readActionField,
  tidyListText,
  writeActionField,
  type ActionParams,
} from '../lib/actionParams';
import { Input, Textarea } from './kit';

/** Mount with a key per node and action, so the insert target resets with the selection. */
export function ActionParamFields({
  action,
  params,
  disabled,
  previousNodeIds,
  onChange,
}: {
  action: string | undefined;
  params: ActionParams;
  disabled: boolean;
  previousNodeIds: string[];
  onChange: (params: ActionParams) => void;
}) {
  const fields = actionFields(action);
  const [targetKey, setTargetKey] = useState(
    () => (fields.find((f) => f.kind === 'textarea') ?? fields[0]).key,
  );
  const target = fields.find((f) => f.key === targetKey) ?? fields[0];
  const targetText = readActionField(params, target);

  return (
    <div className="space-y-3">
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
