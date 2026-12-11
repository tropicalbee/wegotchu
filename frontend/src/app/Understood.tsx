import { Check, ChevronLeft, Lock, X } from "lucide-react";
import { Button } from "@/components/ui/button";
import { cn } from "@/lib/utils";
import { LogoMark } from "../landing/Logo";

// Design state: Ellie checking what her agent understood from her calendar.

type Guess = { text: string; answer?: "yes" | "no" };
type Plan = { title: string; when: string; guesses: Guess[]; flex: "Fixed" | "Can move" | "Can skip" };

const PLANS: Plan[] = [
  {
    title: "Clinic appointment",
    when: "Tue 17:00 to 18:00, Clinic",
    guesses: [{ text: "William drives you there", answer: "yes" }, { text: "You need a ride back too" }],
    flex: "Can move",
  },
  {
    title: "Book club",
    when: "Thu 18:30 to 20:00, Library",
    guesses: [{ text: "You get there on your own" }],
    flex: "Can skip",
  },
];

function YesNo({ answer }: { answer?: "yes" | "no" }) {
  return (
    <span className="flex shrink-0 gap-1.5">
      {(["yes", "no"] as const).map((a) => {
        const on = answer === a;
        const Icon = a === "yes" ? Check : X;
        return (
          <button
            key={a}
            type="button"
            aria-pressed={on}
            aria-label={a === "yes" ? "Yes" : "No"}
            className={cn(
              "grid size-9 place-items-center rounded-full border transition-colors active:bg-raised",
              on ? "border-ink bg-ink text-paper" : "border-line-strong text-ink-2 hover:text-ink",
            )}
          >
            <Icon className="size-4" strokeWidth={2.25} />
          </button>
        );
      })}
    </span>
  );
}

export function Understood() {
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
        <h1 className="mt-4 text-[1.5rem] leading-tight font-semibold tracking-[-0.02em] text-ink">Here’s what we understood</h1>
        <p className="mt-2 text-[0.9375rem] text-ink-2">Tap yes or no. Your agent uses this when a plan breaks.</p>
        <p className="mt-3 flex items-center gap-1.5 text-[0.8125rem] text-ink-3">
          <Lock className="size-3.5" strokeWidth={2} />
          Marks what only your agent sees.
        </p>

        <ul className="mt-6 flex flex-col gap-8">
          {PLANS.map((plan) => (
            <li key={plan.title}>
              <h2 className="text-[1rem] font-semibold tracking-[-0.01em] text-ink">{plan.title}</h2>
              <p className="num text-[0.8125rem] text-ink-3">{plan.when}</p>

              <ul className="mt-3 divide-y divide-line border-y border-line">
                {plan.guesses.map((g) => (
                  <li key={g.text} className="flex items-center gap-3 py-2.5">
                    <span className="min-w-0 flex-1 text-[0.9375rem] text-ink">{g.text}</span>
                    <YesNo answer={g.answer} />
                  </li>
                ))}
              </ul>

              <p className="mt-4 flex items-center gap-1.5 text-[0.8125rem] text-ink-2">
                <Lock aria-label="Private" className="size-3.5 text-ink-3" strokeWidth={2} />
                If it clashes
              </p>
              <div className="mt-2 flex flex-wrap gap-2">
                {(["Fixed", "Can move", "Can skip"] as const).map((f) => (
                  <button
                    key={f}
                    type="button"
                    aria-pressed={plan.flex === f}
                    className={cn(
                      "h-9 rounded-full border px-3.5 text-[0.875rem] transition-colors active:bg-raised",
                      plan.flex === f ? "border-ink bg-ink text-paper" : "border-line-strong text-ink-2 hover:text-ink",
                    )}
                  >
                    {f}
                  </button>
                ))}
              </div>
            </li>
          ))}
        </ul>
      </main>

      <footer className="shrink-0 px-5 pt-3 pb-[max(1rem,env(safe-area-inset-bottom))]">
        <Button className="h-11 w-full rounded-full text-[0.9375rem] active:opacity-85">Looks right</Button>
        <p className="mt-2.5 text-center text-[0.8125rem] text-ink-3">Anything you skip, your agent asks about later.</p>
      </footer>
    </div>
  );
}
