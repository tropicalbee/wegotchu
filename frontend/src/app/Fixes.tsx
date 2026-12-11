import { ArrowRight, CalendarClock, Check, CircleDashed, Download, GitBranch, Unlink } from "lucide-react";
import { Badge } from "@/components/ui/badge";
import { cn } from "@/lib/utils";
import { LogoMark } from "../landing/Logo";
import { Persona } from "../landing/Persona";
import { LOG, ROUTE } from "../landing/run";
import { Face, Inspector, Sidebar } from "./Desktop";

// Design state: Sarah (admin) on her laptop at 16:41. Two views, both from the landing page's app window:
// /fixes lists every fix as the thread's plan card, newest first; /fixes/<run> is one fix in full, the
// finished run as the landing window plays it. Layout only: wiring renders from the runs and GET /runs/{id};
// the past fixes are sample data.

type Fix = {
  id: string;
  said: string;
  by: string;
  when: string;
  title: string;
  outcome: string;
  /** The repair as three people: who it fell to, who took it over, and who it was for. */
  from: string;
  to: string;
  forWhom: string;
  edge: string;
  waiting?: string;
};

const FIXES: Fix[] = [
  {
    id: "r6",
    said: "My meeting is running till 18:30",
    by: "Sarah",
    when: "Today 16:38",
    title: "Sophie’s pickup is covered",
    outcome: "Ellie’s clinic moves to 16:30, so William can take her and still get Sophie.",
    from: "Sarah",
    to: "William",
    forWhom: "Sophie",
    edge: "PICKS_UP 17:30",
    waiting: "William",
  },
  { id: "r5", said: "Flight lands at 19:10, can’t do bath time", by: "William", when: "Thu 10 Dec", title: "Bath time is covered", outcome: "Sarah covered for William.", from: "William", to: "Sarah", forWhom: "Sophie", edge: "BATH 19:00" },
  { id: "r4", said: "Stuck at the office until 7", by: "Sarah", when: "Tue 8 Dec", title: "Sophie’s pickup is covered", outcome: "Emma covered for Sarah.", from: "Sarah", to: "Emma", forWhom: "Sophie", edge: "PICKS_UP 17:30" },
  { id: "r3", said: "Car’s in the shop all day", by: "William", when: "Tue 1 Dec", title: "Ellie’s ride is covered", outcome: "Emma covered for William.", from: "William", to: "Emma", forWhom: "Ellie", edge: "DRIVES 10:00" },
];

/**
 * One repair drawn as the household graph draws it: the link that broke dashed, the link that replaced it
 * solid. Eucalyptus only once the fix is applied; an open fix draws its proposal in ink.
 */
function Repair({ fix, large }: { fix: Fix; large?: boolean }) {
  const fixed = !fix.waiting;
  const pos = { from: [26, 24], to: [26, 86], dep: [164, 55] } as const;
  const node = (key: keyof typeof pos, name: string, lit: boolean) => {
    const [x, y] = pos[key];
    return (
      <g>
        <circle cx={x} cy={y} r={13} fill="var(--pane)" stroke={lit ? "var(--fix)" : "var(--line-strong)"} strokeWidth={1.5} />
        {lit && <circle cx={x} cy={y} r={13} fill="rgba(127,181,166,0.14)" />}
        <text x={x} y={y + 4.5} textAnchor="middle" className={cn("text-[11px] font-medium", lit ? "fill-fix-ink" : "fill-ink-2")}>
          {name[0]}
        </text>
      </g>
    );
  };
  const label = "fill-ink-3 font-mono text-[8.5px]";
  return (
    <svg
      viewBox="0 0 190 110"
      className={cn("shrink-0", large ? "w-[14rem]" : "w-[10.5rem]")}
      role="img"
      aria-label={`${fix.from} could no longer do it; ${fix.to} ${fixed ? "covered" : "is asked to cover"} for ${fix.forWhom}`}
    >
      <line x1={39} y1={26} x2={151} y2={52} stroke="var(--ink-3)" strokeWidth={1.25} strokeDasharray="4 4" />
      <line
        x1={39}
        y1={84}
        x2={151}
        y2={58}
        stroke={fixed ? "var(--fix)" : "var(--ink-2)"}
        strokeWidth={fixed ? 2 : 1.5}
      />
      {large && (
        <>
          <text x={92} y={30} textAnchor="middle" className={label} transform="rotate(13 92 30)">broken</text>
          <text x={92} y={88} textAnchor="middle" className={cn(label, fixed && "fill-fix-ink")} transform="rotate(-13 92 88)">
            {fix.edge}
          </text>
        </>
      )}
      {node("from", fix.from, false)}
      {node("to", fix.to, fixed)}
      {node("dep", fix.forWhom, fixed)}
      <text x={164} y={84} textAnchor="middle" className="fill-ink-3 text-[9.5px]">{fix.forWhom}</text>
    </svg>
  );
}

function Who({ fix }: { fix: Fix }) {
  return (
    <span className="flex flex-wrap items-center gap-x-4 gap-y-1 text-[0.8125rem] whitespace-nowrap">
      <span className="flex items-center gap-1.5 text-ink-3">
        <Persona who={fix.by.toLowerCase()} className="size-4" />
        {fix.by} reported it
      </span>
      <span className={cn("flex items-center gap-1.5", fix.waiting ? "text-ink-2" : "text-fix-ink")}>
        <Persona who={fix.to.toLowerCase()} className="size-4" />
        {fix.waiting ? `${fix.to}’s agent was asked` : `${fix.to}’s agent said yes`}
      </span>
    </span>
  );
}

function Shell({ crumb, children, wide }: { crumb: React.ReactNode; children: React.ReactNode; wide?: boolean }) {
  return (
    <div className="flex h-dvh flex-col bg-paper text-ink">
      <header className="flex h-12 shrink-0 items-center gap-3 border-b border-line px-4 text-[0.875rem]">
        <LogoMark className="size-[1.375rem] text-ink" />
        <span className="text-ink-3">Our family</span>
        <span className="text-ink-3">/</span>
        {crumb}
        <span className="ml-auto flex items-center gap-3">
          <span className="rounded-md border border-line px-2 py-0.5 font-mono text-[0.75rem] text-ink-3">mock</span>
          <Face name="Sarah" className="size-7" />
        </span>
      </header>
      <div
        className={cn(
          "grid min-h-0 flex-1 grid-cols-[14rem_minmax(0,1fr)]",
          wide ? "xl:grid-cols-[15rem_minmax(0,1fr)_23rem]" : "xl:grid-cols-[15rem_minmax(0,1fr)]",
        )}
      >
        <Sidebar active="Fixes" />
        {children}
      </div>
    </div>
  );
}

function Tag({ tone, children }: { tone: "broken" | "hop"; children: React.ReactNode }) {
  return (
    <Badge
      variant="outline"
      className={cn(
        "shrink-0 text-[0.8125rem]",
        tone === "broken" ? "border-dashed border-ink-2 text-ink" : "border-line-strong text-ink-2",
      )}
    >
      {children}
    </Badge>
  );
}

/** /fixes: every fix as the thread's plan card, the open one first. */
export function Fixes() {
  const open = FIXES.find((f) => f.waiting);
  const done = FIXES.filter((f) => !f.waiting);
  return (
    <Shell crumb={<span className="text-ink">Fixes</span>}>
      <main className="min-h-0 overflow-y-auto [scrollbar-width:none]">
        <div className="mx-auto w-full max-w-[44rem] px-8 pt-8 pb-12">
          <h1 className="text-[1.25rem] font-semibold tracking-[-0.02em] text-ink">Fixes</h1>
          <p className="mt-1 text-[0.875rem] text-ink-3">1 waiting on an answer, 3 fixed since 1 Dec</p>

          {open && (
            <a
              href="#"
              className="mt-6 flex items-center gap-7 rounded-2xl border border-line-strong bg-pane p-6 transition-colors hover:border-ink-3"
            >
              <span className="min-w-0 flex-1">
                <span className="flex items-baseline gap-3 text-[0.8125rem] text-ink-3">
                  <span className="min-w-0 truncate">“{open.said}”</span>
                  <span className="num shrink-0">{open.when}</span>
                </span>
                <span className="mt-2.5 block text-[1.125rem] leading-snug font-semibold tracking-[-0.015em] text-ink">
                  {open.title}
                </span>
                <span className="mt-1 block text-[0.875rem] text-ink-2">{open.outcome}</span>
                <span className="mt-4 flex flex-col items-start gap-3">
                  <Badge variant="outline" className="border-line-strong text-[0.75rem] text-ink-2">
                    <CircleDashed className="size-3" strokeWidth={2} /> Waiting on {open.waiting}
                  </Badge>
                  <Who fix={open} />
                </span>
              </span>
              <Repair fix={open} large />
            </a>
          )}

          <h2 className="mt-10 text-[0.8125rem] font-normal text-ink-3">Fixed</h2>
          <ol className="mt-2.5 flex flex-col">
            {done.map((fix) => (
              <li key={fix.id} className="border-b border-line last:border-b-0">
                <a href="#" className="-mx-3 flex items-center gap-6 rounded-xl px-3 py-4 transition-colors hover:bg-raised/50">
                  <Repair fix={fix} />
                  <span className="min-w-0 flex-1">
                    <span className="flex items-baseline gap-3">
                      <span className="min-w-0 truncate text-[0.9375rem] font-medium text-ink">{fix.title}</span>
                      <span className="num ml-auto shrink-0 text-[0.8125rem] text-ink-3">{fix.when}</span>
                    </span>
                    <span className="mt-0.5 block truncate text-[0.8125rem] text-ink-3">“{fix.said}”</span>
                    <span className="mt-2.5 block">
                      <Who fix={fix} />
                    </span>
                  </span>
                </a>
              </li>
            ))}
          </ol>
        </div>
      </main>
    </Shell>
  );
}

/** /fixes/<run>: one fix in full, laid out as the landing page's app window at the end of the run. */
export function FixDetail() {
  return (
    <Shell
      wide
      crumb={
        <>
          <a href="#" className="text-ink-3 hover:text-ink">Fixes</a>
          <span className="text-ink-3">/</span>
          <span className="truncate text-ink">Sarah’s meeting ran late</span>
        </>
      }
    >
      <main className="min-h-0 overflow-y-auto [scrollbar-width:none]">
        <div className="mx-auto flex w-full max-w-[44rem] flex-col gap-3.5 px-8 pt-7 pb-12 text-[0.9375rem] leading-snug">
          <div className="flex items-start gap-3">
            <CalendarClock className="mt-0.5 size-4 shrink-0 text-ink-2" strokeWidth={1.75} />
            <div className="min-w-0">
              <h1 className="text-ink">
                <span className="font-medium">Sarah</span>: weekly sync now ends 18:30
              </h1>
              <p className="num mt-0.5 text-[0.875rem] text-ink-3">It was 17:00. Matched to Weekly sync on Tue 15 Dec.</p>
            </div>
          </div>
          <div className="flex items-start gap-3">
            <Unlink className="mt-0.5 size-4 shrink-0 text-ink-2" strokeWidth={1.75} />
            <p className="min-w-0 flex-1 text-ink">Sophie’s 17:30 school pickup has no driver</p>
            <Tag tone="broken">Broken</Tag>
          </div>
          <div className="flex items-start gap-3">
            <GitBranch className="mt-0.5 size-4 shrink-0 text-ink-2" strokeWidth={1.75} />
            <p className="min-w-0 flex-1 text-ink">If William covers, Ellie misses her 17:00 clinic</p>
            <Tag tone="hop">Hop 2</Tag>
          </div>

          <div className="mt-1 rounded-lg border border-line bg-pane p-3.5 font-mono text-[0.8125rem] leading-[1.75]">
            {LOG.map((line) => (
              <div key={line.t} className="grid grid-cols-[3rem_6.25rem_minmax(0,1fr)] gap-x-2">
                <samp className="num text-ink-3">{line.t}</samp>
                <samp className={cn("flex items-center gap-1.5 self-start", line.fixed ? "text-fix-ink" : "text-ink-3")}>
                  <Persona who={line.who} className="size-4" />
                  {line.who}
                </samp>
                <samp className={cn("min-w-0", line.fixed ? "text-fix-ink" : "text-ink")}>{line.text}</samp>
              </div>
            ))}
          </div>

          <article className="mt-2 rounded-2xl border border-line-strong bg-pane p-5">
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
                  <span className="text-ink">{step.text}</span>
                  {step.note && <span className="ml-auto shrink-0 text-[0.8125rem] text-ink-3">{step.note}</span>}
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
            <div className="mt-4 flex items-center gap-4 border-t border-line pt-4 text-[0.8125rem]">
              <span className="text-ink-3">Applies once William says yes. Then everyone’s calendar updates.</span>
              <a href="#" className="ml-auto inline-flex shrink-0 items-center gap-1.5 text-ink-2 hover:text-ink">
                <Download className="size-3.5" strokeWidth={2} />
                My calendar
              </a>
            </div>
          </article>

          <nav className="mt-2 flex flex-wrap items-center gap-x-5 gap-y-2 text-[0.8125rem]" aria-label="Ask why">
            <span className="text-ink-3">Ask why</span>
            {["Why not William?", "Why not Emma?", "Why move Ellie?"].map((q) => (
              <a key={q} href="#" className="inline-flex items-center gap-1 text-ink-2 hover:text-ink">
                {q}
                <ArrowRight className="size-3.5" strokeWidth={2} />
              </a>
            ))}
          </nav>
        </div>
      </main>
      <Inspector />
    </Shell>
  );
}
