import { useState } from "react";
import { ChevronLeft, Plus, X } from "lucide-react";
import { Button } from "@/components/ui/button";
import { cn } from "@/lib/utils";
import { LogoMark } from "../landing/Logo";

// Design state: Sarah on step 2, four places added, setting travel times for School.

type Place = { name: string; from: string; note?: string };

const PLACES: Place[] = [
  { name: "Home", from: "Where most days start" },
  { name: "Sarah’s work", from: "25 min from home" },
  { name: "William’s work", from: "20 min from home" },
  { name: "School", from: "15 min from home" },
  { name: "Clinic", from: "Add travel times", note: "missing" },
];

const SUGGESTED = ["Grocery", "Gym", "Emma’s work"];

const MINUTES = [5, 10, 15, 20, 30, 45];

const LEGS = [
  { to: "Home", minutes: 15 },
  { to: "Sarah’s work", minutes: 25 },
  { to: "William’s work", minutes: null },
  { to: "Clinic", minutes: 10 },
];

/** How long between this place and the others: one row per place, tap a time. */
function TravelSheet({ onClose }: { onClose: () => void }) {
  return (
    <div className="fixed inset-0 z-20 flex items-end justify-center">
      <button type="button" aria-label="Close" onClick={onClose} className="absolute inset-0 bg-paper/70" />
      <section
        role="dialog"
        aria-modal="true"
        aria-labelledby="travel-title"
        className="relative w-full max-w-[30rem] rounded-t-3xl border-t border-line-strong bg-pane px-5 pt-3 pb-[max(1.25rem,env(safe-area-inset-bottom))]"
      >
        <span aria-hidden className="mx-auto block h-1 w-9 rounded-full bg-line-strong" />
        <header className="mt-4 flex items-start">
          <div>
            <h2 id="travel-title" className="text-[1.0625rem] font-semibold tracking-[-0.01em] text-ink">
              Getting to School
            </h2>
            <p className="mt-0.5 text-[0.8125rem] text-ink-3">By car, on a normal day. A guess is fine.</p>
          </div>
          <button
            type="button"
            onClick={onClose}
            aria-label="Close"
            className="-mt-1 ml-auto grid size-9 place-items-center rounded-full text-ink-3 hover:bg-raised hover:text-ink"
          >
            <X className="size-[1.125rem]" strokeWidth={2} />
          </button>
        </header>

        <ul className="mt-3 divide-y divide-line">
          {LEGS.map((leg) => (
            <li key={leg.to} className="py-3">
              <p className="flex items-baseline">
                <span className="text-[0.9375rem] text-ink">From {leg.to}</span>
                <span className="num ml-auto text-[0.8125rem] text-ink-3">
                  {leg.minutes ? `${leg.minutes} min` : "Not set"}
                </span>
              </p>
              <div className="-mx-5 mt-2 flex gap-1.5 overflow-x-auto px-5 [scrollbar-width:none]">
                {MINUTES.map((m) => (
                  <button
                    key={m}
                    type="button"
                    aria-pressed={leg.minutes === m}
                    className={cn(
                      "num h-8 shrink-0 rounded-full border px-3 text-[0.8125rem] transition-colors active:bg-raised",
                      leg.minutes === m ? "border-ink bg-ink text-paper" : "border-line-strong text-ink-2 hover:text-ink",
                    )}
                  >
                    {m}
                  </button>
                ))}
                {(() => {
                  const custom = leg.minutes !== null && !MINUTES.includes(leg.minutes);
                  return (
                    <button
                      type="button"
                      aria-pressed={custom}
                      className={cn(
                        "num h-8 shrink-0 rounded-full border px-3 text-[0.8125rem] transition-colors active:bg-raised",
                        custom ? "border-ink bg-ink text-paper" : "border-line-strong text-ink-2 hover:text-ink",
                      )}
                    >
                      {custom ? leg.minutes : "Other"}
                    </button>
                  );
                })()}
              </div>
            </li>
          ))}
        </ul>

        <Button className="mt-3 h-11 w-full rounded-full text-[0.9375rem] active:opacity-85">Save</Button>
      </section>
    </div>
  );
}

/** Somewhere else: a name, whose place it is, and how far it is from home. */
function AddPlace({ onClose }: { onClose: () => void }) {
  return (
    <div className="fixed inset-0 z-20 flex items-end justify-center">
      <button type="button" aria-label="Close" onClick={onClose} className="absolute inset-0 bg-paper/70" />
      <section
        role="dialog"
        aria-modal="true"
        aria-labelledby="place-title"
        className="relative w-full max-w-[30rem] rounded-t-3xl border-t border-line-strong bg-pane px-5 pt-3 pb-[max(1.25rem,env(safe-area-inset-bottom))]"
      >
        <span aria-hidden className="mx-auto block h-1 w-9 rounded-full bg-line-strong" />
        <header className="mt-4 flex items-center">
          <h2 id="place-title" className="text-[1.0625rem] font-semibold tracking-[-0.01em] text-ink">
            Add a place
          </h2>
          <button
            type="button"
            onClick={onClose}
            aria-label="Close"
            className="ml-auto grid size-9 place-items-center rounded-full text-ink-3 hover:bg-raised hover:text-ink"
          >
            <X className="size-[1.125rem]" strokeWidth={2} />
          </button>
        </header>

        <label htmlFor="place-name" className="mt-4 block text-[0.8125rem] text-ink-2">
          Name
        </label>
        <input
          id="place-name"
          defaultValue="Swimming pool"
          className="mt-1.5 h-11 w-full rounded-xl border border-line-strong bg-paper px-3.5 text-[1rem] text-ink"
        />
        <p className="mt-1.5 text-[0.8125rem] text-ink-3">Use the name your calendar uses, so events match it.</p>

        <p className="mt-4 text-[0.8125rem] text-ink-2">Whose place is it?</p>
        <div className="mt-2 flex flex-wrap gap-2">
          {["Everyone’s", "Sarah’s", "William’s", "Ellie’s", "Emma’s"].map((who) => (
            <button
              key={who}
              type="button"
              aria-pressed={who === "Everyone’s"}
              className={cn(
                "h-9 rounded-full border px-3.5 text-[0.875rem] transition-colors active:bg-raised",
                who === "Everyone’s" ? "border-ink bg-ink text-paper" : "border-line-strong text-ink-2 hover:text-ink",
              )}
            >
              {who}
            </button>
          ))}
        </div>

        <p className="mt-4 flex items-baseline text-[0.8125rem] text-ink-2">
          From home
          <span className="num ml-auto text-ink-3">10 min</span>
        </p>
        <div className="-mx-5 mt-2 flex gap-1.5 overflow-x-auto px-5 [scrollbar-width:none]">
          {MINUTES.map((m) => (
            <button
              key={m}
              type="button"
              aria-pressed={m === 10}
              className={cn(
                "num h-8 shrink-0 rounded-full border px-3 text-[0.8125rem] transition-colors active:bg-raised",
                m === 10 ? "border-ink bg-ink text-paper" : "border-line-strong text-ink-2 hover:text-ink",
              )}
            >
              {m}
            </button>
          ))}
        </div>

        <Button className="mt-5 h-11 w-full rounded-full text-[0.9375rem] active:opacity-85">Add Swimming pool</Button>
        <p className="mt-2.5 text-center text-[0.8125rem] text-ink-3">You can add times from other places after.</p>
      </section>
    </div>
  );
}

export function Places() {
  const [sheet, setSheet] = useState(() => new URLSearchParams(window.location.search).has("sheet"));
  const [adding, setAdding] = useState(() => new URLSearchParams(window.location.search).has("add"));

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
        <span className="num w-10 text-right text-[0.8125rem] text-ink-3">2 of 3</span>
      </header>

      <main className="min-h-0 flex-1 overflow-y-auto px-5 [scrollbar-width:none] [&::-webkit-scrollbar]:hidden">
        <h1 className="mt-4 text-[1.5rem] leading-tight font-semibold tracking-[-0.02em] text-ink">Where does your day go?</h1>
        <p className="mt-2 text-[0.9375rem] text-ink-2">
          Travel times let us check a plan really works, not just that the hours are free.
        </p>

        <ul className="mt-7 divide-y divide-line border-y border-line">
          {PLACES.map((p) => (
            <li key={p.name}>
              <button
                type="button"
                onClick={() => setSheet(true)}
                className="flex w-full items-center gap-3 py-3.5 text-left active:bg-pane"
              >
                <span className="min-w-0 flex-1">
                  <span className="block text-[0.9375rem] font-medium text-ink">{p.name}</span>
                  <span className={cn("block text-[0.8125rem]", p.note ? "text-ink-2" : "text-ink-3")}>{p.from}</span>
                </span>
                <ChevronLeft className="size-4 rotate-180 text-ink-3" strokeWidth={2} />
              </button>
            </li>
          ))}
        </ul>

        <p className="mt-6 text-[0.8125rem] text-ink-2">Add more</p>
        <div className="mt-2 flex flex-wrap gap-2">
          {SUGGESTED.map((name) => (
            <button
              key={name}
              type="button"
              className="flex h-9 items-center gap-1.5 rounded-full border border-dashed border-line-strong pr-3.5 pl-3 text-[0.875rem] text-ink-2 transition-colors hover:text-ink active:bg-raised"
            >
              <Plus className="size-3.5" strokeWidth={2.25} />
              {name}
            </button>
          ))}
          <button
            type="button"
            onClick={() => setAdding(true)}
            className="flex h-9 items-center gap-1.5 rounded-full border border-dashed border-line-strong pr-3.5 pl-3 text-[0.875rem] text-ink-2 transition-colors hover:text-ink active:bg-raised"
          >
            <Plus className="size-3.5" strokeWidth={2.25} />
            Somewhere else
          </button>
        </div>
      </main>

      <footer className="shrink-0 px-5 pt-3 pb-[max(1rem,env(safe-area-inset-bottom))]">
        <Button className="h-11 w-full rounded-full text-[0.9375rem] active:opacity-85">Continue</Button>
        <p className="mt-2.5 text-center text-[0.8125rem] text-ink-3">Clinic has no travel times yet. You can add them later.</p>
      </footer>

      {sheet && <TravelSheet onClose={() => setSheet(false)} />}
      {adding && <AddPlace onClose={() => setAdding(false)} />}
    </div>
  );
}
