import { ArrowUp, Check, HeartHandshake, MessagesSquare, Route, Search, Settings, ShieldCheck, Users, X } from "lucide-react";
import { Avatar, AvatarFallback } from "@/components/ui/avatar";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { cn } from "@/lib/utils";
import { LogoMark } from "../landing/Logo";
import { Persona } from "../landing/Persona";

// Design state: Sarah (admin) on her office laptop at 16:41. The fix is out; Ellie approved, William has not yet.

const PEOPLE = [
  { id: "sarah", name: "Sarah", note: "Mom, you" },
  { id: "william", name: "William", note: "Asked to cover", fixed: true },
  { id: "ellie", name: "Ellie", note: "Clinic moved to 16:30", fixed: true },
  { id: "emma", name: "Emma", note: "Not asked again" },
  { id: "sophie", name: "Sophie", note: "Pickup 17:30", fixed: true },
];

const ROUTE = [
  { time: "16:15", text: "William leaves home with Ellie" },
  { time: "16:30", text: "Ellie’s clinic, was 17:00" },
  { time: "17:15", text: "Clinic to school, 10 min" },
  { time: "17:30", text: "William picks up Sophie" },
];

const STEPS = [
  { who: "william", name: "William’s agent", text: "can’t take it as things stand, Ellie needs a ride." },
  { who: "emma", name: "Emma’s agent", text: "Emma could skip gym." },
  { who: "fairness", name: "Fairness", text: "not Emma again, she covered 3 of the last 4." },
  { who: "ellie", name: "Ellie’s agent", text: "the clinic can see Ellie at 16:30." },
];

const PLANS = [
  { title: "Ellie’s clinic to 16:30, William drives both", verdict: "Chosen", ok: true },
  { title: "Emma skips gym and takes the pickup", verdict: "Unfair: her 4th in a row" },
  { title: "William takes the pickup", verdict: "Ellie left without a ride" },
];

export function Face({ name, fixed, className }: { name: string; fixed?: boolean; className?: string }) {
  return (
    <Avatar className={cn("size-7 border border-line-strong", className)}>
      <AvatarFallback
        className={cn("text-[0.75rem] font-medium", fixed ? "bg-fix-soft text-fix-ink" : "bg-raised text-ink-2")}
      >
        {name[0]}
      </AvatarFallback>
    </Avatar>
  );
}

export function Sidebar({ active = "Family thread" }: { active?: string }) {
  const nav = [
    { icon: MessagesSquare, label: "Family thread" },
    { icon: Route, label: "Fixes", count: "1" },
    { icon: HeartHandshake, label: "Who covered" },
    { icon: Search, label: "Explore" },
  ];
  return (
    <aside className="flex min-h-0 flex-col border-r border-line px-3 py-4">
      <nav className="flex flex-col gap-0.5" aria-label="Main">
        {nav.map(({ icon: Icon, label, count }) => (
          <a
            key={label}
            href="#"
            aria-current={label === active ? "page" : undefined}
            className={cn(
              "flex h-9 items-center gap-2.5 rounded-lg px-2.5 text-[0.875rem]",
              label === active ? "bg-raised text-ink" : "text-ink-2 hover:bg-raised/60 hover:text-ink",
            )}
          >
            <Icon className="size-4" strokeWidth={1.75} />
            {label}
            {count && <span className="num ml-auto text-[0.75rem] text-ink-3">{count}</span>}
          </a>
        ))}
      </nav>

      <p className="mt-7 px-2.5 text-[0.75rem] text-ink-3">People</p>
      <ul className="mt-1.5 flex flex-col gap-0.5">
        {PEOPLE.map((p) => (
          <li key={p.id} className="flex items-center gap-2.5 rounded-lg px-2.5 py-1.5">
            <Face name={p.name} fixed={p.fixed} />
            <span className="min-w-0">
              <span className="block text-[0.875rem] text-ink">{p.name}</span>
              <span className="block truncate text-[0.75rem] text-ink-3">{p.note}</span>
            </span>
          </li>
        ))}
      </ul>

      <div className="mt-auto flex flex-col gap-0.5 border-t border-line pt-3">
        {[
          { icon: Users, label: "Family", note: "Admin" },
          { icon: Settings, label: "Settings" },
        ].map(({ icon: Icon, label, note }) => (
          <a
            key={label}
            href="#"
            aria-current={label === active ? "page" : undefined}
            className={cn(
              "flex h-9 items-center gap-2.5 rounded-lg px-2.5 text-[0.875rem]",
              label === active ? "bg-raised text-ink" : "text-ink-2 hover:bg-raised/60 hover:text-ink",
            )}
          >
            <Icon className="size-4" strokeWidth={1.75} />
            {label}
            {note && <span className="ml-auto text-[0.75rem] text-ink-3">{note}</span>}
          </a>
        ))}
      </div>
    </aside>
  );
}

function Bubble({ mine, children }: { mine?: boolean; children: React.ReactNode }) {
  return (
    <p
      className={cn(
        "max-w-[26rem] rounded-[1.15rem] px-3.5 py-2 text-[0.9375rem] leading-snug",
        mine ? "bg-ink text-paper" : "bg-raised text-ink",
      )}
    >
      {children}
    </p>
  );
}

/** Sarah's view of the fix: she is not asked, so the card shows who still has to say yes. */
function PlanCard() {
  return (
    <article className="rounded-2xl border border-line-strong bg-pane p-5">
      <div className="flex items-start gap-3">
        <div className="min-w-0">
          <h2 className="text-[1rem] leading-snug font-semibold tracking-[-0.01em] text-ink">Sophie’s pickup is covered</h2>
          <p className="mt-1 text-[0.875rem] text-ink-2">
            Ellie’s clinic moves to 16:30, so William can take her and still get Sophie.
          </p>
        </div>
        <Badge variant="outline" className="ml-auto shrink-0 border-line-strong text-[0.75rem] text-ink-2">
          Waiting on 1
        </Badge>
      </div>

      <ol className="mt-4 ml-1 border-l border-line-strong pl-4">
        {ROUTE.map((step) => (
          <li key={step.time} className="relative flex items-baseline gap-3 pb-2.5 last:pb-0">
            <span className="absolute top-[0.45rem] -left-[1.2rem] size-[0.4375rem] rounded-full border border-ink-3 bg-pane" />
            <span className="num w-10 shrink-0 text-[0.8125rem] text-ink-3">{step.time}</span>
            <span className="text-[0.9375rem] text-ink">{step.text}</span>
          </li>
        ))}
      </ol>

      <div className="mt-5 grid grid-cols-2 gap-3 border-t border-line pt-4">
        <div className="flex items-center gap-2.5">
          <Face name="Ellie" fixed />
          <span className="text-[0.8125rem]">
            <span className="block text-ink">Ellie</span>
            <span className="flex items-center gap-1 text-fix-ink">
              <Check className="size-3.5" strokeWidth={2.5} /> Approved
            </span>
          </span>
        </div>
        <div className="flex items-center gap-2.5">
          <Face name="William" />
          <span className="text-[0.8125rem]">
            <span className="block text-ink">William</span>
            <span className="block text-ink-3">Not answered yet</span>
          </span>
        </div>
      </div>
    </article>
  );
}

function Thread() {

  return (
    <section className="flex min-h-0 min-w-0 flex-col">
      <div
        className="min-h-0 flex-1 overflow-y-auto [scrollbar-width:none] [mask-image:linear-gradient(to_bottom,#000_calc(100%-2.5rem),transparent)]"
      >
        <ol className="mx-auto flex w-full max-w-[42rem] flex-col gap-6 px-8 pt-8 pb-10">
          <li className="text-center text-[0.75rem] text-ink-3">Today 12:05</li>
          <li className="flex items-start gap-2.5">
            <Face name="Ellie" className="mt-[1.3rem]" />
            <div className="flex flex-col items-start gap-1">
              <span className="px-3 text-[0.75rem] text-ink-3">Ellie</span>
              <Bubble>Clinic at 5 today. William is driving me</Bubble>
            </div>
          </li>
          <li className="text-center text-[0.75rem] text-ink-3">16:38</li>
          <li className="flex flex-col items-end gap-1">
            <Bubble mine>My meeting is running till 18:30</Bubble>
            <Bubble mine>Can someone get Sophie?</Bubble>
          </li>
          <li className="flex flex-col gap-3">
            <div className="flex items-start gap-2.5">
              <span className="mt-[1.3rem] grid size-7 shrink-0 place-items-center rounded-[0.45rem] bg-ink text-paper">
                <LogoMark className="size-4" />
              </span>
              <div className="flex min-w-0 flex-col items-start gap-1">
                <span className="px-3 text-[0.75rem] text-ink-3">wegotchu</span>
                <Bubble>We’ve got Sophie’s pickup. Here’s a fix that works for everyone.</Bubble>
              </div>
            </div>
            <PlanCard />
            <div className="rounded-2xl border border-line px-5 py-4">
              <p className="text-[0.8125rem] text-ink-3">How we got here</p>
              <ul className="mt-3 flex flex-col gap-2.5">
                {STEPS.map((step) => (
                  <li key={step.name} className="flex gap-2.5">
                    <Persona who={step.who} className="mt-0.5 size-4" />
                    <p className="min-w-0 text-[0.875rem] leading-snug text-ink-2">
                      <span className="font-medium text-ink">{step.name}</span> {step.text}
                    </p>
                  </li>
                ))}
              </ul>
            </div>
          </li>
        </ol>
      </div>

      <form className="mx-auto w-full max-w-[42rem] px-8 pt-2 pb-6" onSubmit={(e) => e.preventDefault()}>
        <label htmlFor="say-desk" className="sr-only">
          Message the family
        </label>
        <div className="relative flex items-center">
          <input
            id="say-desk"
            placeholder="Message the family, or ask why"
            className="h-12 min-w-0 flex-1 rounded-full border border-line-strong bg-pane pr-12 pl-5 text-[0.9375rem] text-ink placeholder:text-ink-3"
          />
          <Button type="submit" size="icon" aria-label="Send" className="absolute right-2 size-8 rounded-full active:opacity-85">
            <ArrowUp className="size-4" strokeWidth={2.5} />
          </Button>
        </div>
      </form>
    </section>
  );
}
/** The live household graph after the fix: the dashed break, the new pickup and the moved clinic. */
function Graph() {
  const node = { sarah: [62, 58], sophie: [296, 58], william: [178, 176], ellie: [296, 272], emma: [58, 236] } as const;
  type Id = keyof typeof node;
  const at = (a: Id, b: Id) => ({ x1: node[a][0], y1: node[a][1], x2: node[b][0], y2: node[b][1] });
  const label = "fill-ink-3 font-mono text-[10.5px]";
  const on = new Set<Id>(["william", "ellie", "sophie"]);
  return (
    <svg viewBox="0 0 360 320" className="h-full w-full" aria-label="Household graph: William now drives Ellie at 16:30 and picks up Sophie at 17:30">
      <line {...at("sarah", "sophie")} stroke="var(--ink-3)" strokeWidth={1.5} strokeDasharray="5 5" />
      <text x={179} y={50} textAnchor="middle" className={label}>PICKS_UP, broken</text>
      <line {...at("emma", "sophie")} stroke="var(--ink-3)" strokeWidth={1.25} strokeDasharray="2 5" opacity={0.5} />
      <text x={150} y={132} textAnchor="middle" className={label} opacity={0.7}>COVERED 3 of 4</text>
      <line {...at("william", "ellie")} stroke="var(--fix)" strokeWidth={2.25} />
      <text x={228} y={248} textAnchor="end" className={cn(label, "fill-fix-ink")}>DRIVES 16:30</text>
      <line {...at("william", "sophie")} stroke="var(--fix)" strokeWidth={2.25} />
      <text x={250} y={124} className={cn(label, "fill-fix-ink")}>PICKS_UP 17:30</text>
      {(Object.keys(node) as Id[]).map((id) => {
        const [x, y] = node[id];
        const fixed = on.has(id);
        return (
          <g key={id}>
            <circle cx={x} cy={y} r={19} fill="var(--window)" />
            <circle cx={x} cy={y} r={19} fill={fixed ? "rgba(127,181,166,0.14)" : "var(--raised)"} stroke={fixed ? "var(--fix)" : "var(--line-strong)"} strokeWidth={1.5} />
            <text x={x} y={y + 5} textAnchor="middle" className={cn("text-[13px] font-medium", fixed ? "fill-fix-ink" : "fill-ink")}>
              {id[0].toUpperCase()}
            </text>
            <text x={x} y={y + 37} textAnchor="middle" className="fill-ink-2 text-[12px]">
              {id[0].toUpperCase() + id.slice(1)}
            </text>
          </g>
        );
      })}
    </svg>
  );
}

export function Inspector() {
  return (
    <aside className="hidden min-h-0 flex-col border-l border-line xl:flex">
      <div className="flex h-11 shrink-0 items-center justify-between border-b border-line px-4">
        <span className="text-[0.875rem] text-ink">Household graph</span>
        <span className="text-[0.75rem] text-ink-3">Live from Relate</span>
      </div>
      <div className="h-[19rem] shrink-0 px-3 pt-3">
        <Graph />
      </div>

      <div className="min-h-0 flex-1 overflow-y-auto border-t border-line px-4 py-4 [scrollbar-width:none]">
        <p className="text-[0.8125rem] text-ink-3">Plans tried in a sandbox copy</p>
        <p className="mt-0.5 text-[0.75rem] text-ink-3">
          Each one in its own throwaway Relate graph (<code className="font-mono text-ink-2">:memory:</code>)
        </p>
        <ul className="mt-2.5 flex flex-col gap-2">
          {PLANS.map((plan) => (
            <li
              key={plan.title}
              className={cn(
                "rounded-xl border px-3.5 py-3",
                plan.ok ? "border-[var(--fix-edge)] bg-fix-soft" : "border-line bg-pane",
              )}
            >
              <p className={cn("text-[0.875rem] leading-snug", plan.ok ? "text-ink" : "text-ink-2")}>{plan.title}</p>
              <p className={cn("mt-1 flex items-center gap-1.5 text-[0.75rem]", plan.ok ? "text-fix-ink" : "text-ink-3")}>
                {plan.ok ? <Check className="size-3.5" strokeWidth={2.5} /> : <X className="size-3.5" strokeWidth={2} />}
                {plan.verdict}
              </p>
            </li>
          ))}
        </ul>
        <p className="mt-4 flex items-center gap-1.5 text-[0.75rem] text-ink-3">
          <ShieldCheck className="size-3.5" strokeWidth={1.75} />4 of 4 rules pass for the chosen plan
        </p>
      </div>
    </aside>
  );
}

/** Laptop and tablet: the thread in the middle, people on the left, the graph and the plans that lost on the right. */
export function Desktop() {
  return (
    <div className="flex h-dvh flex-col bg-paper text-ink">
      <header className="flex h-12 shrink-0 items-center gap-3 border-b border-line px-4 text-[0.875rem]">
        <LogoMark className="size-[1.375rem] text-ink" />
        <span className="text-ink-3">Our family</span>
        <span className="text-ink-3">/</span>
        <span className="text-ink">Family thread</span>
        <span className="ml-auto flex items-center gap-3">
          <span className="rounded-md border border-line px-2 py-0.5 font-mono text-[0.75rem] text-ink-3">mock</span>
          <Face name="Sarah" className="size-7" />
        </span>
      </header>
      <div className="grid min-h-0 flex-1 grid-cols-[14rem_minmax(0,1fr)] xl:grid-cols-[15rem_minmax(0,1fr)_23rem]">
        <Sidebar />
        <Thread />
        <Inspector />
      </div>
    </div>
  );
}
