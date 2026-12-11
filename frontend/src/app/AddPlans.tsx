import { ChevronLeft, Plus } from "lucide-react";
import { Button } from "@/components/ui/button";
import { cn } from "@/lib/utils";
import { LogoMark } from "../landing/Logo";

// Design state: Sarah adding Sophie's school pickup by hand on her phone, one plan already added.

const ADDED = [{ title: "Weekly sync", when: "Tue 15:00 to 17:00", where: "Sarah’s work" }];

const REPEAT = ["Once", "Weekdays", "Every week"];
const WHERE = ["School", "Sarah’s work", "Home", "Clinic"];
const FOR = ["Just me", "Sophie"];

function Chips({ options, on }: { options: string[]; on: string }) {
  return (
    <div className="mt-2 flex flex-wrap gap-2">
      {options.map((o) => (
        <button
          key={o}
          type="button"
          aria-pressed={o === on}
          className={cn(
            "h-9 rounded-full border px-3.5 text-[0.875rem] transition-colors active:bg-raised",
            o === on ? "border-ink bg-ink text-paper" : "border-line-strong text-ink-2 hover:text-ink",
          )}
        >
          {o}
        </button>
      ))}
    </div>
  );
}

function Field({ id, label, value, type = "text" }: { id: string; label: string; value: string; type?: string }) {
  return (
    <div className="min-w-0 flex-1">
      <label htmlFor={id} className="block text-[0.8125rem] text-ink-2">
        {label}
      </label>
      <input
        id={id}
        type={type}
        defaultValue={value}
        className="num mt-1.5 h-11 w-full rounded-xl border border-line-strong bg-pane px-3.5 text-[1rem] text-ink [color-scheme:dark]"
      />
    </div>
  );
}

export function AddPlans() {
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
        <span className="w-10" />
      </header>

      <main className="min-h-0 flex-1 overflow-y-auto px-5 [scrollbar-width:none] [&::-webkit-scrollbar]:hidden">
        <h1 className="mt-4 text-[1.5rem] leading-tight font-semibold tracking-[-0.02em] text-ink">Add your plans</h1>
        <p className="mt-2 text-[0.9375rem] text-ink-2">Only the ones others rely on: pickups, rides, appointments, work.</p>

        <ul className="mt-6 divide-y divide-line border-y border-line">
          {ADDED.map((p) => (
            <li key={p.title} className="py-3">
              <span className="block text-[0.9375rem] font-medium text-ink">{p.title}</span>
              <span className="num block text-[0.8125rem] text-ink-3">
                {p.when}, {p.where}
              </span>
            </li>
          ))}
        </ul>

        <section aria-labelledby="new-plan" className="mt-6 rounded-2xl border border-line-strong bg-pane p-4">
          <h2 id="new-plan" className="flex items-center gap-2 text-[0.9375rem] font-medium text-ink">
            <Plus className="size-4 text-ink-3" strokeWidth={2.25} />
            New plan
          </h2>

          <div className="mt-4">
            <Field id="plan-title" label="What" value="Pick up Sophie" />
          </div>
          <div className="mt-3 flex gap-3">
            <Field id="plan-start" label="From" value="17:30" type="time" />
            <Field id="plan-end" label="To" value="17:45" type="time" />
          </div>

          <p className="mt-4 text-[0.8125rem] text-ink-2">Repeats</p>
          <Chips options={REPEAT} on="Weekdays" />
          <p className="mt-4 text-[0.8125rem] text-ink-2">Where</p>
          <Chips options={WHERE} on="School" />
          <p className="mt-4 text-[0.8125rem] text-ink-2">Who is it for?</p>
          <Chips options={FOR} on="Sophie" />
          <p className="mt-2 text-[0.8125rem] text-ink-3">You’re down as Sophie’s driver for this.</p>

          <Button variant="outline" className="mt-5 h-10 w-full rounded-full border-line-strong bg-transparent text-[0.9375rem] text-ink active:bg-raised">
            Add plan
          </Button>
        </section>
      </main>

      <footer className="shrink-0 px-5 pt-3 pb-[max(1rem,env(safe-area-inset-bottom))]">
        <Button className="h-11 w-full rounded-full text-[0.9375rem] active:opacity-85">Done</Button>
      </footer>
    </div>
  );
}
