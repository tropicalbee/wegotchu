import { cn } from "@/lib/utils";

/** A row whose whole width turns one setting on or off. */
export function SwitchRow({ label, hint, on, disabled, onChange, className }: { label: string; hint?: string; on: boolean; disabled?: boolean; onChange: () => void; className?: string }) {
  return (
    <button type="button" role="switch" aria-checked={on} aria-label={label} disabled={disabled} onClick={onChange} className={cn("flex min-h-14 w-full items-center gap-3 py-3 text-left outline-none focus-visible:ring-2 focus-visible:ring-ink/70 disabled:cursor-default", className)}>
      <span className="min-w-0 flex-1">
        <span className="block text-body text-ink">{label}</span>
        {hint && <span aria-live="polite" className="block text-caption text-ink-3">{hint}</span>}
      </span>
      <span aria-hidden className={cn("flex h-6 w-10 shrink-0 rounded-full border p-0.5", on ? "justify-end border-ink bg-ink" : "justify-start border-line-strong", disabled && !on && "opacity-40")}>
        <span className={cn("size-[1.125rem] rounded-full", on ? "bg-paper" : "bg-ink-3")} />
      </span>
    </button>
  );
}
