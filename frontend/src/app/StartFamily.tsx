import { useState } from "react";
import { ChevronLeft, Plus, X } from "lucide-react";
import { Avatar, AvatarFallback } from "@/components/ui/avatar";
import { Button } from "@/components/ui/button";
import { cn } from "@/lib/utils";
import { LogoMark } from "../landing/Logo";

// Design state: Sarah setting up her family, four people added, about to add one more.

type Member = { name: string; about: string; you?: boolean; child?: boolean; invite?: boolean };

const PEOPLE: Member[] = [
  { name: "Sarah", about: "Drives", you: true, invite: true },
  { name: "William", about: "Partner, drives", invite: true },
  { name: "Sophie", about: "Daughter, 8", child: true },
  { name: "Ellie", about: "William’s mother, doesn’t drive", invite: true },
];

const ROLES = ["Partner", "Child", "Grandparent", "Sibling", "Other"];

function Face({ name, className }: { name: string; className?: string }) {
  return (
    <Avatar className={cn("size-10 border border-line-strong", className)}>
      <AvatarFallback className="bg-raised text-[0.875rem] font-medium text-ink-2">{name[0]}</AvatarFallback>
    </Avatar>
  );
}

function Choice({ on, children }: { on?: boolean; children: React.ReactNode }) {
  return (
    <button
      type="button"
      aria-pressed={on}
      className={cn(
        "h-9 rounded-full border px-3.5 text-[0.875rem] transition-colors active:bg-raised",
        on ? "border-ink bg-ink text-paper" : "border-line-strong text-ink-2 hover:text-ink",
      )}
    >
      {children}
    </button>
  );
}

function Toggle({ on, label, hint }: { on?: boolean; label: string; hint: string }) {
  return (
    <label className="flex items-center gap-3 py-3">
      <span className="min-w-0 flex-1">
        <span className="block text-[0.9375rem] text-ink">{label}</span>
        <span className="block text-[0.8125rem] text-ink-3">{hint}</span>
      </span>
      <span
        role="switch"
        aria-checked={on}
        className={cn(
          "relative h-6 w-10 shrink-0 rounded-full border transition-colors",
          on ? "border-ink bg-ink" : "border-line-strong bg-raised",
        )}
      >
        <span
          className={cn(
            "absolute top-[0.1875rem] size-4 rounded-full transition-transform motion-reduce:transition-none",
            on ? "translate-x-[1.1875rem] bg-paper" : "translate-x-[0.1875rem] bg-ink-3",
          )}
        />
      </span>
    </label>
  );
}

/** The add-a-person sheet: one name, who they are, two plain questions. */
function AddPerson({ onClose }: { onClose: () => void }) {
  return (
    <div className="fixed inset-0 z-20 flex items-end justify-center">
      <button type="button" aria-label="Close" onClick={onClose} className="absolute inset-0 bg-paper/70" />
      <section
        role="dialog"
        aria-modal="true"
        aria-labelledby="add-title"
        className="relative w-full max-w-[30rem] rounded-t-3xl border-t border-line-strong bg-pane px-5 pt-3 pb-[max(1.25rem,env(safe-area-inset-bottom))]"
      >
        <span aria-hidden className="mx-auto block h-1 w-9 rounded-full bg-line-strong" />
        <header className="mt-4 flex items-center">
          <h2 id="add-title" className="text-[1.0625rem] font-semibold tracking-[-0.01em] text-ink">
            Add a person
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

        <label htmlFor="person-name" className="mt-4 block text-[0.8125rem] text-ink-2">
          Name
        </label>
        <input
          id="person-name"
          defaultValue="Emma"
          className="mt-1.5 h-11 w-full rounded-xl border border-line-strong bg-paper px-3.5 text-[1rem] text-ink"
        />

        <p className="mt-4 text-[0.8125rem] text-ink-2">Who is Emma to you?</p>
        <div className="mt-2 flex flex-wrap gap-2">
          {ROLES.map((role) => (
            <Choice key={role} on={role === "Sibling"}>
              {role}
            </Choice>
          ))}
        </div>

        <div className="mt-3 divide-y divide-line">
          <Toggle on label="Can drive" hint="We can ask Emma to cover a ride" />
          <Toggle on label="Has a phone" hint="Emma gets an invite and her own agent" />
        </div>

        <Button className="mt-4 h-11 w-full rounded-full text-[0.9375rem] active:opacity-85">Add Emma</Button>
      </section>
    </div>
  );
}

export function StartFamily() {
  const [sheet, setSheet] = useState(() => new URLSearchParams(window.location.search).has("sheet"));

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
        <span className="num w-10 text-right text-[0.8125rem] text-ink-3">1 of 3</span>
      </header>

      <main className="min-h-0 flex-1 overflow-y-auto px-5 [scrollbar-width:none] [&::-webkit-scrollbar]:hidden">
        <h1 className="mt-4 text-[1.5rem] leading-tight font-semibold tracking-[-0.02em] text-ink">Who’s in your family?</h1>
        <p className="mt-2 text-[0.9375rem] text-ink-2">
          Add everyone who shares pickups, rides and appointments. Kids too.
        </p>

        <label htmlFor="family" className="mt-7 block text-[0.8125rem] text-ink-2">
          Family name
        </label>
        <input
          id="family"
          defaultValue="Our family"
          className="mt-1.5 h-11 w-full rounded-xl border border-line-strong bg-pane px-3.5 text-[1rem] text-ink"
        />

        <ul className="mt-7 divide-y divide-line border-y border-line">
          {PEOPLE.map((p) => (
            <li key={p.name}>
              <button type="button" className="flex w-full items-center gap-3 py-3 text-left active:bg-pane">
                <Face name={p.name} />
                <span className="min-w-0 flex-1">
                  <span className="flex items-baseline gap-2">
                    <span className="text-[0.9375rem] font-medium text-ink">{p.name}</span>
                    {p.you && <span className="text-[0.8125rem] text-ink-3">You</span>}
                  </span>
                  <span className="block truncate text-[0.8125rem] text-ink-3">{p.about}</span>
                </span>
                {p.invite && !p.you && <span className="text-[0.8125rem] text-ink-3">Invite ready</span>}
                {p.child && <span className="text-[0.8125rem] text-ink-3">No phone</span>}
              </button>
            </li>
          ))}
        </ul>

        <button
          type="button"
          onClick={() => setSheet(true)}
          className="mt-3 flex h-12 w-full items-center gap-3 rounded-xl px-1 text-left text-[0.9375rem] text-ink-2 hover:text-ink active:bg-pane"
        >
          <span className="grid size-10 place-items-center rounded-full border border-dashed border-line-strong">
            <Plus className="size-[1.125rem]" strokeWidth={2} />
          </span>
          Add a person
        </button>
      </main>

      <footer className="shrink-0 px-5 pt-3 pb-[max(1rem,env(safe-area-inset-bottom))]">
        <Button className="h-11 w-full rounded-full text-[0.9375rem] active:opacity-85">
          Continue with 4 people
        </Button>
        <p className="mt-2.5 text-center text-[0.8125rem] text-ink-3">You can add people later.</p>
      </footer>

      {sheet && <AddPerson onClose={() => setSheet(false)} />}
    </div>
  );
}
