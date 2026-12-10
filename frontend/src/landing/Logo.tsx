/** The wegotchu mark: two arms cupped under a dot, someone caught before they fall. */
export function LogoMark({ className }: { className?: string }) {
  return (
    <svg viewBox="0 0 24 24" fill="none" aria-hidden className={className}>
      <circle cx="12" cy="7.5" r="3.25" fill="currentColor" />
      <path d="M4.5 11.5a7.5 7.5 0 0 0 15 0" stroke="currentColor" strokeWidth="2.75" strokeLinecap="round" />
    </svg>
  );
}

export function Wordmark({ className }: { className?: string }) {
  return (
    <span className={className}>
      <span className="inline-flex items-center gap-2">
        <LogoMark className="size-[1.375rem]" />
        <span className="text-[1.125rem] font-semibold tracking-[-0.02em]">wegotchu</span>
      </span>
    </span>
  );
}
