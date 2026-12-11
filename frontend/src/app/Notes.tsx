import { ChevronLeft, Lock, X } from "lucide-react";
import { Button } from "@/components/ui/button";
import { cn } from "@/lib/utils";
import { LogoMark } from "../landing/Logo";

// Design state: Ellie adding the things only her agent should know.

const NOTES = [
  { kind: "Limit", text: "I can’t drive after dark" },
  { kind: "Preference", text: "Mornings are easier for me than evenings" },
];

const IDEAS = ["Max 1 extra pickup a week", "No plans on Sundays", "I need 30 min after appointments"];

export function Notes() {
  return (
    <div className="mx-auto flex h-dvh max-w-[30rem] flex-col bg-paper sm:border-x sm:border-line">
      <header className="flex h-14 shrink-0 items-center gap-2 px-2 pt-[env(safe-area-inset-top)]">
        <button
          type="button"
          aria-label="Back"
          className="grid size-10 place-items-center rounded-full text-ink-2 hover:bg-raised hover:text-ink"
        >
          <ChevronLeft className="size-5" strokeWidth={2} />
        </button>
        <LogoMark className="mx-auto size-[1.375rem] text-ink" />
        <span className="num w-10 text-right text-[0.8125rem] text-ink-3">3 of 3</span>
      </header>

      <main className="min-h-0 flex-1 overflow-y-auto px-5 [scrollbar-width:none] [&::-webkit-scrollbar]:hidden">
        <h1 className="mt-4 text-[1.5rem] leading-tight font-semibold tracking-[-0.02em] text-ink">Just for your agent</h1>
        <p className="mt-2 flex items-start gap-1.5 text-[0.9375rem] text-ink-2">
          <Lock className="mt-1 size-3.5 shrink-0 text-ink-3" strokeWidth={2} />
          Locked to you. Your family only sees your agent’s yes, no or counter.
        </p>

        <ul className="mt-6 divide-y divide-line border-y border-line">
          {NOTES.map((n) => (
            <li key={n.text} className="flex items-center gap-3 py-3">
              <span className="min-w-0 flex-1">
                <span className="block text-[0.9375rem] text-ink">{n.text}</span>
                <span className="block text-[0.8125rem] text-ink-3">{n.kind}</span>
              </span>
              <button
                type="button"
                aria-label={`Remove ${n.text}`}
                className="grid size-9 place-items-center rounded-full text-ink-3 hover:bg-raised hover:text-ink"
              >
                <X className="size-4" strokeWidth={2} />
              </button>
            </li>
          ))}
        </ul>

        <label htmlFor="note" className="mt-6 block text-[0.8125rem] text-ink-2">
          Add a note
        </label>
        <div className="mt-1.5 flex gap-2">
          <input
            id="note"
            placeholder="For your agent only"
            className="h-11 min-w-0 flex-1 rounded-xl border border-line-strong bg-pane px-3.5 text-[1rem] text-ink placeholder:text-ink-3"
          />
          <Button variant="outline" className="h-11 rounded-xl border-line-strong bg-transparent px-4 text-[0.9375rem] active:bg-raised">
            Add
          </Button>
        </div>

        <div className="mt-3 flex flex-wrap gap-2">
          {IDEAS.map((idea) => (
            <button
              key={idea}
              type="button"
              className={cn(
                "h-9 rounded-full border border-dashed border-line-strong px-3.5 text-[0.875rem] text-ink-2 transition-colors hover:text-ink active:bg-raised",
              )}
            >
              {idea}
            </button>
          ))}
        </div>
      </main>

      <footer className="shrink-0 px-5 pt-3 pb-[max(1rem,env(safe-area-inset-bottom))]">
        <Button className="h-11 w-full rounded-full text-[0.9375rem] active:opacity-85">Finish</Button>
        <p className="mt-2.5 text-center text-[0.8125rem] text-ink-3">You can change these any time.</p>
      </footer>
    </div>
  );
}
