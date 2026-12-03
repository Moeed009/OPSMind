/** OpsMind mark: linked steps resolving into one node. */
export function BrandMark({ className = 'h-7 w-7' }: { className?: string }) {
  return (
    <svg viewBox="0 0 28 28" className={`shrink-0 ${className}`} aria-hidden="true">
      <rect width="28" height="28" rx="7" fill="var(--primary-solid)" />
      <path
        d="M8 8.5h4a4 4 0 0 1 4 4v3a4 4 0 0 0 4 4M8 19.5h12"
        fill="none"
        stroke="#fff"
        strokeOpacity=".65"
        strokeWidth="1.8"
        strokeLinecap="round"
      />
      <circle cx="8" cy="8.5" r="2.2" fill="#fff" />
      <circle cx="8" cy="19.5" r="2.2" fill="#fff" />
      <circle cx="20" cy="19.5" r="2.8" fill="#fff" />
    </svg>
  );
}

export function Brand({ className = '' }: { className?: string }) {
  return (
    <span className={`inline-flex items-center gap-2.5 ${className}`}>
      <BrandMark />
      <span className="font-display text-[15px] font-semibold text-[var(--text)]">OpsMind</span>
    </span>
  );
}
