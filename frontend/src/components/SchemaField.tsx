import { useState } from 'react';
import { Textarea } from './kit';

type Schema = Record<string, unknown>;

/** JSON object editor. Mount with a key per node: the draft is local so half-typed JSON is allowed. */
export function SchemaField({
  value,
  disabled,
  onChange,
}: {
  value: Schema | null | undefined;
  disabled: boolean;
  onChange: (schema: Schema | null) => void;
}) {
  const [draft, setDraft] = useState(() => (value ? JSON.stringify(value, null, 2) : ''));
  const [invalid, setInvalid] = useState(false);

  function handleChange(next: string) {
    setDraft(next);
    if (!next.trim()) {
      setInvalid(false);
      onChange(null);
      return;
    }
    try {
      const parsed: unknown = JSON.parse(next);
      if (typeof parsed !== 'object' || parsed === null || Array.isArray(parsed)) throw new Error();
      setInvalid(false);
      onChange(parsed as Schema);
    } catch {
      setInvalid(true);
    }
  }

  return (
    <Textarea
      label="Fields to extract (JSON)"
      rows={5}
      className="font-mono text-xs"
      spellCheck={false}
      disabled={disabled}
      value={draft}
      placeholder={'{\n  "invoice_number": "string"\n}'}
      hint="Every key listed here must appear in the result."
      error={invalid ? 'Not a valid JSON object. The last valid version is kept.' : undefined}
      onChange={(e) => handleChange(e.target.value)}
    />
  );
}
