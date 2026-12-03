import { useId, type ReactNode, type SelectHTMLAttributes } from 'react';

const BASE_SELECT_CLASSES =
  'block w-full rounded-[var(--radius-md)] border border-[var(--border)] bg-[var(--surface)] h-9 px-3 text-sm text-[var(--text)] shadow-[var(--shadow-xs)] transition-colors duration-150 hover:border-[var(--border-hover)] focus:border-[var(--primary)] focus:ring-[3px] focus:ring-[var(--primary-glow)] focus:outline-none disabled:bg-[var(--surface-muted)] disabled:text-[var(--text-subtle)] disabled:cursor-not-allowed';

export interface SelectProps extends SelectHTMLAttributes<HTMLSelectElement> {
  label?: string;
  hint?: string;
  error?: string;
  children: ReactNode;
}

export function Select({
  label,
  hint,
  error,
  children,
  className = '',
  id: providedId,
  ...rest
}: SelectProps) {
  const generatedId = useId();
  const id = providedId ?? generatedId;

  return (
    <div className="space-y-1.5">
      {label && (
        <label htmlFor={id} className="block text-[13px] font-medium text-[var(--text)]">
          {label}
        </label>
      )}
      <select
        id={id}
        aria-invalid={error ? true : undefined}
        aria-describedby={error ? `${id}-error` : hint ? `${id}-hint` : undefined}
        className={`${BASE_SELECT_CLASSES} ${
          error ? 'border-[var(--danger)] focus:border-[var(--danger)] focus:ring-[var(--danger-soft)]' : ''
        } ${className}`}
        {...rest}
      >
        {children}
      </select>
      {error ? (
        <p id={`${id}-error`} role="alert" className="text-xs font-medium text-[var(--danger)]">
          {error}
        </p>
      ) : hint ? (
        <p id={`${id}-hint`} className="text-xs text-[var(--text-subtle)]">
          {hint}
        </p>
      ) : null}
    </div>
  );
}

export interface SelectFieldProps extends SelectProps {
  label: string;
}

export function SelectField(props: SelectFieldProps) {
  return <Select {...props} />;
}
