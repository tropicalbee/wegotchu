import { useLayoutEffect, useRef, useState } from "react";
import { ArrowUp, Check, ChevronDown, HeartHandshake, ShieldCheck } from "lucide-react";
import { Avatar, AvatarFallback } from "@/components/ui/avatar";
import { Button } from "@/components/ui/button";
import { cn } from "@/lib/utils";
import { LogoMark } from "../landing/Logo";
import { Persona } from "../landing/Persona";

// Design state: William's phone at 16:40 on the seed day, the plan waiting for his approval.

const CHIPS = ["Running late", "Can’t do pickup", "Why not Emma?", "Who has Sophie?"];

const ROUTE = [
  { time: "16:15", text: "Leave home with Ellie" },
  { time: "16:30", text: "Ellie’s clinic, was 17:00" },
  { time: "17:15", text: "Clinic to school, 10 min" },
  { time: "17:30", text: "Pick up Sophie" },
];

type Step = { who: string; name: string; text: string; yours?: boolean };

const STEPS: Step[] = [
  { who: "william", name: "Your agent", text: "can’t take it as things stand, Ellie needs a ride.", yours: true },
  { who: "emma", name: "Emma’s agent", text: "Emma could skip gym." },
  { who: "fairness", name: "Fairness", text: "not Emma again, she covered 3 of the last 4." },
  { who: "ellie", name: "Ellie’s agent", text: "the clinic can see Ellie at 16:30." },
];

function Face({ name, fixed, className }: { name: string; fixed?: boolean; className?: string }) {
  return (
    <Avatar className={cn("size-8 border border-line-strong", className)}>
      <AvatarFallback
        className={cn("text-[0.75rem] font-medium", fixed ? "bg-fix-soft text-fix-ink" : "bg-raised text-ink-2")}
      >
        {name[0]}
      </AvatarFallback>
    </Avatar>
  );
}

/** A run of bubbles from one sender, as in any family group chat: theirs on the left, yours on the right. */
function Bubbles({ from, face, mine, children }: { from?: string; face?: React.ReactNode; mine?: boolean; children: React.ReactNode }) {
  return (
    <li className={cn("flex items-start gap-2", mine && "justify-end")}>
      {!mine && <span className={cn("shrink-0", from && "mt-[1.3rem]")}>{face}</span>}
      <div className={cn("flex min-w-0 flex-col gap-1", mine ? "items-end" : "items-start")}>
        {from && <span className="px-3 text-[0.75rem] text-ink-3">{from}</span>}
        {children}
      </div>
    </li>
  );
}

function Bubble({ mine, children }: { mine?: boolean; children: React.ReactNode }) {
  return (
    <p
      className={cn(
        "max-w-[17rem] rounded-[1.15rem] px-3.5 py-2 text-[0.9375rem] leading-snug",
        mine ? "bg-ink text-paper" : "bg-raised text-ink",
      )}
    >
      {children}
    </p>
  );
}

function Stamp({ children }: { children: string }) {
  return <li className="pt-2 text-center text-[0.75rem] text-ink-3">{children}</li>;
}

function AppFace() {
  return (
    <span className="grid size-7 shrink-0 place-items-center rounded-[0.45rem] bg-ink text-paper">
      <LogoMark className="size-4" />
    </span>
  );
}

/** The agents' talk, folded away by default; open it to see how the plan was reached and to overrule your agent. */
function HowWeGotHere() {
  const [open, setOpen] = useState(false);
  return (
    <div className="mt-2.5">
      <button
        type="button"
        aria-expanded={open}
        onClick={() => setOpen((v) => !v)}
        className="flex h-9 items-center gap-2 rounded-full border border-line pr-3 pl-1.5 text-[0.8125rem] text-ink-2 transition-colors hover:bg-raised hover:text-ink active:bg-raised disabled:pointer-events-none disabled:opacity-40 relative after:absolute after:-inset-y-1.5 after:inset-x-0 after:content-['']"
      >
        <span className="flex -space-x-1">
          {["william", "emma", "ellie"].map((who) => (
            <span key={who} className="grid size-6 place-items-center rounded-full border border-line-strong bg-raised">
              <Persona who={who} className="size-3.5" />
            </span>
          ))}
        </span>
        How we got here
        <ChevronDown className={cn("size-3.5 transition-transform motion-reduce:transition-none", open && "rotate-180")} strokeWidth={2} />
      </button>

      {open && (
        <ul className="mt-3 flex flex-col gap-2.5 pl-1">
          {STEPS.map((step) => (
            <li key={step.name} className="flex gap-2.5">
              <Persona who={step.who} className="mt-0.5 size-4" />
              <div className="min-w-0 text-[0.875rem] leading-snug text-ink-2">
                <span className="font-medium text-ink">{step.name}</span> {step.text}
                {step.yours && (
                  <span className="mt-2 flex gap-2">
                    <Button variant="outline" className="h-8 rounded-full border-line-strong bg-transparent px-3 text-[0.8125rem] active:bg-raised">
                      That’s right
                    </Button>
                    <Button variant="outline" className="h-8 rounded-full border-line-strong bg-transparent px-3 text-[0.8125rem] active:bg-raised">
                      Not this time
                    </Button>
                  </span>
                )}
              </div>
            </li>
          ))}
        </ul>
      )}
    </div>
  );
}

/** The plan William is asked to approve: the day as a short timeline, then one clear choice. */
function PlanCard() {
  return (
    <article className="mt-1 rounded-2xl border border-line-strong bg-pane p-4">
      <h2 className="text-[1rem] leading-snug font-semibold tracking-[-0.01em] text-ink">William, can you cover today?</h2>
      <p className="mt-1 text-[0.875rem] text-ink-2">Ellie’s clinic moves to 16:30, so you can take her and still get Sophie.</p>

      <ol className="mt-4 ml-1 border-l border-line-strong pl-4">
        {ROUTE.map((step) => (
          <li key={step.time} className="relative flex items-baseline gap-3 pb-2.5 last:pb-0">
            <span className="absolute top-[0.45rem] -left-[1.2rem] size-[0.4375rem] rounded-full border border-ink-3 bg-pane" />
            <span className="num w-10 shrink-0 text-[0.8125rem] text-ink-3">{step.time}</span>
            <span className="text-[0.9375rem] text-ink">{step.text}</span>
          </li>
        ))}
      </ol>

      <div className="mt-4 flex flex-col gap-1 text-[0.75rem] text-ink-3">
        <p className="flex items-center gap-1.5">
          <ShieldCheck className="size-3.5 shrink-0" strokeWidth={1.75} />
          Checked: no clashes
        </p>
        <p className="flex items-center gap-1.5">
          <HeartHandshake className="size-3.5 shrink-0" strokeWidth={1.75} />
          Fair: you covered 0 of the last 4
        </p>
        <p className="flex items-center gap-1.5 text-fix-ink">
          <Check className="size-3.5 shrink-0" strokeWidth={2.5} />
          Ellie approved
        </p>
      </div>

      <footer className="mt-4 flex items-center gap-2 border-t border-line pt-4">
        <Button className="h-10 rounded-full px-6 text-[0.875rem] active:opacity-85">Approve</Button>
        <Button variant="ghost" className="h-10 rounded-full px-4 text-[0.875rem] text-ink-2 active:bg-raised">
          Decline
        </Button>
      </footer>
    </article>
  );
}

export function FamilyThread() {
  const scroller = useRef<HTMLElement>(null);
  useLayoutEffect(() => {
    const el = scroller.current;
    if (el) el.scrollTop = el.scrollHeight;
  }, []);

  return (
    <div className="mx-auto flex h-dvh max-w-[30rem] flex-col bg-paper sm:border-x sm:border-line">
      <header className="flex shrink-0 items-center gap-3 border-b border-line px-4 pt-[max(0.625rem,env(safe-area-inset-top))] pb-2.5">
        <span aria-hidden className="relative size-10 shrink-0">
          <Face name="Sarah" className="absolute top-0 left-0 size-[1.625rem]" />
          <Face name="William" className="absolute right-0 bottom-0 size-[1.625rem] ring-2 ring-paper" />
        </span>
        <div className="min-w-0 leading-tight">
          <h1 className="text-[0.9375rem] font-semibold tracking-[-0.01em] text-ink">Our family</h1>
          <p className="truncate text-[0.75rem] text-ink-3">Sarah, William, Ellie, Emma, Sophie</p>
        </div>
        <ChevronDown aria-hidden className="ml-auto size-4 -rotate-90 text-ink-3" strokeWidth={2} />
      </header>

      <main ref={scroller} className="min-h-0 flex-1 overflow-y-auto px-3 [scrollbar-width:none] [&::-webkit-scrollbar]:hidden">
        <ol className="flex min-h-full flex-col justify-end gap-6 pt-6 pb-8">
          <Stamp>Today 12:05</Stamp>
          <Bubbles from="Ellie" face={<Face name="Ellie" className="size-7" />}>
            <Bubble>Clinic at 5 today. William is driving me</Bubble>
          </Bubbles>
          <Bubbles mine>
            <Bubble mine>Leaving at 4:45, Mum</Bubble>
          </Bubbles>
          <Stamp>16:38</Stamp>
          <Bubbles from="Sarah" face={<Face name="Sarah" className="size-7" />}>
            <Bubble>My meeting is running till 18:30</Bubble>
            <Bubble>Can someone get Sophie?</Bubble>
          </Bubbles>
          <Bubbles from="wegotchu" face={<AppFace />}>
            <Bubble>We’ve got Sophie’s pickup. Here’s a fix that works for everyone.</Bubble>
            <div className="w-[18.5rem]">
              <PlanCard />
              <HowWeGotHere />
            </div>
          </Bubbles>
        </ol>
      </main>

      <footer className="shrink-0 px-3 pt-1 pb-[max(1rem,env(safe-area-inset-bottom))]">
        <div className="-mx-3 flex gap-2 overflow-x-auto px-3 py-1.5 mb-1 [scrollbar-width:none]">
          {CHIPS.map((chip) => (
            <button
              key={chip}
              type="button"
              className="h-[2.125rem] shrink-0 rounded-full border border-line-strong px-3.5 text-[0.8125rem] text-ink-2 transition-colors hover:bg-raised hover:text-ink active:bg-raised disabled:pointer-events-none disabled:opacity-40 relative after:absolute after:-inset-y-1.5 after:inset-x-0 after:content-['']"
            >
              {chip}
            </button>
          ))}
        </div>
        <form className="relative flex items-center" onSubmit={(e) => e.preventDefault()}>
          <label htmlFor="say" className="sr-only">
            Message the family
          </label>
          <input
            id="say"
            placeholder="Message the family"
            className="h-11 min-w-0 flex-1 rounded-full border border-line-strong bg-paper pr-12 pl-4 text-[1rem] text-ink placeholder:text-ink-3 disabled:opacity-50"
          />
          <Button type="submit" size="icon" aria-label="Send" className="absolute right-1.5 size-8 rounded-full active:opacity-85 after:absolute after:-inset-1.5 after:content-['']">
            <ArrowUp className="size-4" strokeWidth={2.5} />
          </Button>
        </form>
      </footer>
    </div>
  );
}
