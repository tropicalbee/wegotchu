import api, { type Api } from "./api";
import { navigate } from "./navigation";
import { useUnderstood } from "./useUnderstood";
import { clock } from "./runModel";
import { OnboardingState, FieldError } from "./OnboardingState";
import { Check, ChevronLeft, Lock, X } from "lucide-react";
import { Button } from "@/components/ui/button";
import { cn } from "@/lib/utils";
import { LogoMark } from "../landing/Logo";

// Design state: Ellie checking what her agent understood from her calendar.

function YesNo({ answer, onAnswer }: { answer?: "yes" | "no"; onAnswer: (answer: "yes" | "no") => void }) {
  return (
    <span className="flex shrink-0 gap-1.5">
      {(["yes", "no"] as const).map((a) => {
        const on = answer === a;
        const Icon = a === "yes" ? Check : X;
        return (
          <button
            key={a}
            type="button"
            aria-pressed={on} onClick={() => onAnswer(a)}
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

// The household's own wall-clock day, read from the ISO date so the viewer's zone can't shift it.
const dayOf = (iso: string) => new Date(`${iso.slice(0, 10)}T12:00:00Z`).toLocaleDateString("en-GB", { weekday: "short", day: "numeric", month: "short", timeZone: "UTC" });

export function Understood({ client = api }: { client?: Api }) {
  const state = useUnderstood(client);
  const plans = (state.data?.commitments ?? []).map((c) => ({ ...c, when: `${dayOf(c.start)}, ${clock(c.start)} to ${clock(c.end)}`, guesses: (state.data?.proposals ?? []).filter((p) => p.from_id === c.id && p.kind !== "flexibility"), flex: state.flexibility[c.id] }));
  return (
    <div className="mx-auto flex h-dvh max-w-[30rem] flex-col bg-paper sm:border-x sm:border-line">
      <header className="flex h-14 shrink-0 items-center gap-2 px-2 pt-[env(safe-area-inset-top)]">
        <button
          type="button"
          aria-label="Back" onClick={() => navigate("/app/calendar")}
          className="grid size-10 place-items-center rounded-full text-ink-2 hover:bg-raised hover:text-ink"
        >
          <ChevronLeft className="size-5" strokeWidth={2} />
        </button>
        <LogoMark className="mx-auto h-7 text-ink" />
        <span className="num w-10 text-right text-[0.8125rem] text-ink-3">2 of 3</span>
      </header>

      <main className="min-h-0 flex-1 overflow-y-auto px-5 [scrollbar-width:none] [&::-webkit-scrollbar]:hidden">
        <h1 className="mt-4 text-[1.5rem] leading-tight font-semibold tracking-[-0.02em] text-ink">Here’s what we understood</h1>
        <p className="mt-2 text-[0.9375rem] text-ink-2">Tap yes or no. Your agent uses this when a plan breaks.</p>
        <p className="mt-3 flex items-center gap-1.5 text-[0.8125rem] text-ink-3">
          <Lock className="size-3.5" strokeWidth={2} />
          Marks what only your agent sees.
        </p>

        <OnboardingState status={state.status} error={state.errors.load} retry={state.retry} /><FieldError message={state.errors.confirm} />
        <ul className="mt-6 flex flex-col gap-8">
          {plans.map((plan) => (
            <li key={plan.id}>
              <h2 className="text-[1rem] font-semibold tracking-[-0.01em] text-ink">{plan.title}</h2>
              <p className="num text-[0.8125rem] text-ink-3">{plan.when}</p>

              <ul className="mt-3 divide-y divide-line border-y border-line">
                {plan.guesses.map((g) => (
                  <li key={g.id} className="flex items-center gap-3 py-2.5">
                    <span className="min-w-0 flex-1 text-[0.9375rem] text-ink">{g.reason}</span>
                    <YesNo answer={state.answers[g.id]} onAnswer={(answer) => state.answer(g.id, answer)} />
                  </li>
                ))}
              </ul>

              <p className="mt-4 flex items-center gap-1.5 text-[0.8125rem] text-ink-2">
                <Lock aria-label="Private" className="size-3.5 text-ink-3" strokeWidth={2} />
                If it clashes
              </p>
              <div className="mt-2 flex flex-wrap gap-2">
                {(["fixed", "movable", "droppable"] as const).map((f) => (
                  <button
                    key={f}
                    type="button"
                    aria-pressed={plan.flex === f} onClick={() => state.chooseFlexibility(plan.id, f)}
                    className={cn(
                      "h-9 rounded-full border px-3.5 text-[0.875rem] transition-colors active:bg-raised",
                      plan.flex === f ? "border-ink bg-ink text-paper" : "border-line-strong text-ink-2 hover:text-ink",
                    )}
                  >
                    {{ fixed: "Fixed", movable: "Can move", droppable: "Can skip" }[f]}
                  </button>
                ))}
              </div>
            </li>
          ))}
        </ul>
      </main>

      <footer className="shrink-0 px-5 pt-3 pb-[max(1rem,env(safe-area-inset-bottom))]">
        <Button disabled={state.pending.confirm || state.status === "loading"} onClick={() => void state.confirm()} className="h-11 w-full rounded-full text-[0.9375rem] active:opacity-85">{state.pending.confirm ? "Saving..." : "Looks right"}</Button>
        <p className="mt-2.5 text-center text-[0.8125rem] text-ink-3">Anything you skip, your agent asks about later.</p>
      </footer>
    </div>
  );
}
