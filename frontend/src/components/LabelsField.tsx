import { useState } from 'react';
import { Input } from './kit';

export function LabelsField({
  value,
  disabled,
  onChange,
}: {
  value: string[] | null | undefined;
  disabled: boolean;
  onChange: (labels: string[]) => void;
}) {
  const [draft, setDraft] = useState(() => (value ?? []).join(', '));
  return (
    <Input
      label="Labels (comma-separated)"
      disabled={disabled}
      value={draft}
      onChange={(e) => {
        setDraft(e.target.value);
        onChange(
          e.target.value
            .split(',')
            .map((label) => label.trim())
            .filter(Boolean),
        );
      }}
      onBlur={() => setDraft((value ?? []).join(', '))}
    />
  );
}
