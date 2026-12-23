import { useEffect, useState } from "react";
import { CalendarClock, Check, GitBranch, HeartHandshake, House, Route, Search, Unlink } from "lucide-react";
import { Avatar, AvatarFallback } from "@/components/ui/avatar";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardDescription, CardFooter, CardHeader, CardTitle } from "@/components/ui/card";
import { cn } from "@/lib/utils";
import { LogoMark } from "./Logo";
import { Persona } from "./Persona";
import { BEATS, LOG, TYPE_MS } from "./run";

/** Types `text` out while `typing`; shows it whole otherwise. */
export function TypeLine({ text, typing }: { text: string; typing: boolean }) {
  const [count, setCount] = useState(typing ? 0 : text.length);
  useEffect(() => {
    if (!typing || window.matchMedia("(prefers-reduced-motion: reduce)").matches) {
      setCount(text.length);
      return;
    }
    setCount(0);
    const start = performance.now();
    let frame = requestAnimationFrame(function step(now) {
      const next = Math.min(text.length, Math.floor((now - start) / TYPE_MS));
      setCount(next);
      if (next < text.length) frame = requestAnimationFrame(step);
    });
    return () => cancelAnimationFrame(frame);
  }, [text, typing]);
  const done = count >= text.length;
  return (
    <>
      {text.slice(0, count)}
      {typing && !done && <span className="caret" />}
    </>
  );
}

const PEOPLE = [
  { id: "sarah", name: "Sarah", note: "Mom" },
  { id: "william", name: "William", note: "Dad" },
  { id: "ellie", name: "Ellie", note: "Can't drive" },
  { id: "emma", name: "Emma", note: "Sarah's sister" },
  { id: "sophie", name: "Sophie", note: "8, school ends 17:30" },
];

function shown(beat: number, at: number) {
  return beat >= at ? "true" : "false";
}

function Person({ name, fixed, size = "sm" }: { name: string; fixed?: boolean; size?: "sm" | "default" }) {
  return (
    <Avatar size={size} className="border border-line-strong">
      <AvatarFallback
        className={cn("text-[0.75rem] font-medium", fixed ? "bg-fix-soft text-fix-ink" : "bg-raised text-ink-2")}
      >
        {name[0]}
      </AvatarFallback>
    </Avatar>
  );
}

function Tag({ tone, children }: { tone: "broken" | "hop" | "fixed"; children: React.ReactNode }) {
  return (
    <Badge
      variant="outline"
      className={cn(
        "text-[0.8125rem]",
        tone === "broken" && "border-dashed border-ink-2 text-ink",
        tone === "hop" && "border-line-strong text-ink-2",
        tone === "fixed" && "border-transparent bg-fix-soft text-fix-ink",
      )}
    >
      {tone === "fixed" && <Check strokeWidth={2.5} />}
      {children}
    </Badge>
  );
}

/** Household graph pane: people as nodes, the plan as edges. Breaks dashed, the fix in eucalyptus. */
function GraphPane({ beat }: { beat: number }) {
  const fixed = beat >= BEATS.route;
  const node = { sarah: [70, 64], sophie: [326, 64], william: [196, 196], ellie: [326, 300], emma: [64, 252] } as const;
  type Id = keyof typeof node;
  const line = (a: Id, b: Id) => ({ x1: node[a][0], y1: node[a][1], x2: node[b][0], y2: node[b][1] });
  const mid = (a: Id, b: Id, dy = -8) => ({ x: (node[a][0] + node[b][0]) / 2, y: (node[a][1] + node[b][1]) / 2 + dy });
  const label = "fill-ink-3 font-mono text-[11px]";
  const isFixedNode = (id: Id) => fixed && (id === "william" || id === "ellie" || id === "sophie");

  return (
    <svg viewBox="0 0 400 350" className="h-full w-full" aria-hidden>
      {/* Sarah picks up Sophie: breaks on the disruption */}
      <line
        {...line("sarah", "sophie")}
        className="edge"
        stroke="var(--ink-2)"
        strokeWidth={1.5}
        strokeDasharray={beat >= BEATS.pickup ? "5 5" : undefined}
        opacity={beat >= BEATS.pickup ? 0.7 : 1}
      />
      <text {...mid("sarah", "sophie")} textAnchor="middle" className={label}>
        {beat >= BEATS.pickup ? "PICKS_UP 17:30, broken" : "PICKS_UP 17:30"}
      </text>

      {/* Emma: tried, then withdrawn for fairness */}
      <line
        {...line("emma", "sophie")}
        className="edge"
        stroke="var(--ink-3)"
        strokeWidth={1.5}
        strokeDasharray="2 5"
        opacity={beat >= 7 && beat < BEATS.plan ? 0.9 : beat >= BEATS.plan ? 0.35 : 0}
      />
      <text
        x={150}
        y={146}
        textAnchor="middle"
        className={cn(label, "edge")}
        opacity={beat >= 7 ? (beat >= BEATS.plan ? 0.6 : 1) : 0}
      >
        COVERED 3 of 4
      </text>

      {/* William drives Ellie: the second hop, then moved to 16:30 */}
      <line
        {...line("william", "ellie")}
        className="edge"
        stroke={fixed ? "var(--fix)" : "var(--ink-2)"}
        strokeWidth={fixed ? 2.5 : beat >= BEATS.clinic && beat < BEATS.plan ? 2.5 : 1.5}
      />
      <text {...mid("william", "ellie", 4)} dx={34} className={cn(label, fixed && "fill-fix-ink")}>
        {fixed ? "DRIVES 16:30" : "DRIVES 17:00"}
      </text>

      {/* The fix: William picks up Sophie */}
      <line
        {...line("william", "sophie")}
        className="edge"
        stroke="var(--fix)"
        strokeWidth={2.5}
        opacity={fixed ? 1 : 0}
      />
      <text {...mid("william", "sophie", 0)} dx={18} className={cn(label, "fill-fix-ink edge")} opacity={fixed ? 1 : 0}>
        PICKS_UP 17:30
      </text>

      {(Object.keys(node) as Id[]).map((id) => {
        const [x, y] = node[id];
        const name = PEOPLE.find((p) => p.id === id)!.name;
        const on = isFixedNode(id);
        return (
          <g key={id}>
            <circle
              cx={x}
              cy={y}
              r={20}
              className="edge"
              fill={on ? "rgba(127,181,166,0.14)" : "var(--raised)"}
              stroke={on ? "var(--fix)" : "var(--line-strong)"}
              strokeWidth={1.5}
            />
            <text x={x} y={y + 5} textAnchor="middle" className={cn("text-[14px] font-medium", on ? "fill-fix-ink" : "fill-ink")}>
              {name[0]}
            </text>
            <text x={x} y={y + 40} textAnchor="middle" className="fill-ink-2 text-[13px]">
              {name}
            </text>
          </g>
        );
      })}
    </svg>
  );
}

/** A live wegotchu window replaying the seed run. Decorative: the hero carries a text summary. */
export function LiveRun({ beat }: { beat: number }) {
  const fixed = beat >= BEATS.fixed;

  return (
    <div data-ui className="window relative overflow-hidden rounded-xl text-[0.875rem] leading-snug">
      {/* Title bar */}
      <div className="flex h-11 items-center gap-3 border-b border-line px-4">
        <LogoMark className="size-4 text-ink-2" />
        <span className="text-ink-3">Household</span>
        <span className="text-ink-3">/</span>
        <span className="text-ink-3">Fixes</span>
        <span className="text-ink-3">/</span>
        <span className="truncate text-ink">Sarah's meeting ran late</span>
        <span className="ml-auto hidden items-center gap-2 sm:flex">
          <span className="rounded-md border border-line px-2 py-0.5 font-mono text-[0.75rem] text-ink-3">mock</span>
          <span className="flex -space-x-1.5">
            {PEOPLE.slice(0, 4).map((p) => (
              <Person key={p.id} name={p.name} />
            ))}
          </span>
        </span>
      </div>

      <div className="grid grid-cols-1 sm:h-[40rem] md:grid-cols-[13rem_minmax(0,1fr)] lg:grid-cols-[13rem_minmax(0,1fr)_minmax(0,26rem)]">
        {/* Sidebar */}
        <aside className="hidden flex-col gap-5 border-r border-line p-3 md:flex">
          <nav className="flex flex-col gap-0.5">
            {[
              { icon: House, label: "Home" },
              { icon: Route, label: "Fixes", active: true },
              { icon: HeartHandshake, label: "Who covered" },
              { icon: Search, label: "Explore" },
            ].map(({ icon: Icon, label, active }) => (
              <span
                key={label}
                className={cn(
                  "flex items-center gap-2.5 rounded-md px-2 py-1.5",
                  active ? "bg-raised text-ink" : "text-ink-2",
                )}
              >
                <Icon className="size-4" strokeWidth={1.75} />
                {label}
              </span>
            ))}
          </nav>
          <div>
            <p className="px-2 pb-1.5 text-[0.8125rem] text-ink-3">People</p>
            <ul className="flex flex-col gap-0.5">
              {PEOPLE.map((p) => (
                <li key={p.id} className="flex items-center gap-2.5 rounded-md px-2 py-1.5">
                  <Person
                    name={p.name}
                    fixed={fixed && (p.id === "william" || p.id === "ellie" || p.id === "sophie")}
                  />
                  <span className="min-w-0">
                    <span className="block text-ink">{p.name}</span>
                    <span className="block truncate text-[0.8125rem] text-ink-3">{p.note}</span>
                  </span>
                </li>
              ))}
            </ul>
          </div>
        </aside>

        {/* Run thread */}
        <section className="flex min-w-0 flex-col gap-3 overflow-hidden p-5">
          <div data-shown={shown(beat, BEATS.disruption)} className="beat flex items-start gap-3">
            <CalendarClock className="mt-0.5 size-4 shrink-0 text-ink-2" strokeWidth={1.75} />
            <div className="min-w-0">
              <p className="text-ink">
                <span className="font-medium">Sarah</span>: weekly sync now ends 18:30
              </p>
              <p className="num text-ink-3">It was 17:00. Matched to Weekly sync on Tue 15 Dec.</p>
            </div>
          </div>

          <div data-shown={shown(beat, BEATS.pickup)} className="beat flex items-start gap-3">
            <Unlink className="mt-0.5 size-4 shrink-0 text-ink-2" strokeWidth={1.75} />
            <p className="min-w-0 flex-1 text-ink">Sophie's 17:30 school pickup has no driver</p>
            <Tag tone="broken">Broken</Tag>
          </div>

          <div data-shown={shown(beat, BEATS.clinic)} className="beat flex items-start gap-3">
            <GitBranch className="mt-0.5 size-4 shrink-0 text-ink-2" strokeWidth={1.75} />
            <p className="min-w-0 flex-1 text-ink">If William covers, Ellie misses her 17:00 clinic</p>
            <Tag tone="hop">Hop 2</Tag>
          </div>

          <div
            data-shown={shown(beat, BEATS.agents)}
            className="beat mt-1 rounded-lg border border-line bg-paper/60 p-3 font-mono text-[0.8125rem] leading-[1.7]"
          >
            {LOG.map((line) => (
              <div
                key={line.t}
                className={cn(
                  "grid grid-cols-[5.75rem_minmax(0,1fr)] gap-x-2 sm:grid-cols-[3rem_6.25rem_minmax(0,1fr)]",
                  beat < line.at && "invisible",
                )}
              >
                <samp className="num hidden text-ink-3 sm:block">{line.t}</samp>
                <samp className={cn("flex items-center gap-1.5 self-start", line.fixed ? "text-fix-ink" : "text-ink-3")}>
                  <Persona who={line.who} className="size-4" />
                  {line.who}
                </samp>
                <samp className={cn("min-w-0", line.fixed ? "text-fix-ink" : "text-ink")}>
                  {beat >= line.at && <TypeLine text={line.text} typing={beat === line.at} />}
                </samp>
              </div>
            ))}
          </div>
        </section>

        {/* Graph pane */}
        <section className="hidden min-w-0 flex-col border-l border-line lg:flex">
          <div className="flex h-10 items-center justify-between border-b border-line px-4">
            <span className="text-ink">Graph</span>
            <span className="num font-mono text-[0.75rem] text-ink-3">5 people, 4 edges</span>
          </div>
          <div className="h-[19rem] shrink-0 px-3 pt-2">
            <GraphPane beat={beat} />
          </div>
        </section>
      </div>

      <ApprovalRequest beat={beat} />
    </div>
  );
}

const APPROVE_AFTER_MS = 1600;

/**
 * The product's real moment: the approval request that lands on William's device once the plan holds.
 * His Approve turns into Approved; Ellie's approval is already stacked behind it.
 */
function ApprovalRequest({ beat }: { beat: number }) {
  const fixed = beat >= BEATS.fixed;
  const [approved, setApproved] = useState(false);

  useEffect(() => {
    if (!fixed) {
      setApproved(false);
      return;
    }
    if (window.matchMedia("(prefers-reduced-motion: reduce)").matches) {
      setApproved(true);
      return;
    }
    const timer = window.setTimeout(() => setApproved(true), APPROVE_AFTER_MS);
    return () => window.clearTimeout(timer);
  }, [fixed]);

  return (
    <div
      data-shown={fixed ? "true" : "false"}
      className="float-in relative mx-3 mt-12 mb-4 sm:absolute sm:right-4 sm:bottom-6 sm:left-auto sm:m-0 sm:w-[23.5rem] lg:right-[1.5rem]"
    >
      {/* Ellie's approval, stacked behind like a second notification */}
      <Card
        aria-hidden
        className="absolute inset-x-4 -top-9 h-14 gap-0 rounded-2xl py-0 opacity-80 border border-[var(--glass-edge)] bg-[var(--glass)] shadow-[inset_0_1px_0_var(--glass-highlight),var(--glass-shadow)] backdrop-blur-[20px] backdrop-saturate-150"
      >
        <CardContent className="flex h-full items-start gap-2 px-4 pt-2 text-[0.8125rem] text-ink-2">
          <Check className="mt-0.5 size-3.5 text-fix" strokeWidth={2.5} />
          Ellie approved
        </CardContent>
      </Card>

      <Card data-fixed={approved} className="relative gap-3 rounded-2xl py-4 border border-[var(--glass-edge)] bg-[var(--glass)] shadow-[inset_0_1px_0_var(--glass-highlight),var(--glass-shadow)] backdrop-blur-[20px] backdrop-saturate-150 transition-[border-color,box-shadow] duration-700 data-[fixed=true]:border-[var(--fix-edge)] data-[fixed=true]:shadow-[inset_0_1px_0_var(--glass-highlight),0_0_0_4px_var(--fix-soft),var(--glass-shadow)]">
        <CardHeader className="gap-1 px-4">
          <div className="flex items-center gap-2 text-[0.8125rem] text-ink-3">
            <span className="grid size-5 place-items-center rounded-[0.35rem] bg-ink text-paper">
              <LogoMark className="size-3.5" />
            </span>
            <span className="text-ink-2">wegotchu</span>
            <span className="ml-auto">now</span>
          </div>
          <CardTitle className="pt-1 text-[0.9375rem] font-medium text-ink">
            William, can you cover Tuesday?
          </CardTitle>
          <CardDescription className="text-[0.875rem] leading-snug text-ink-2">
            Drive Ellie to her clinic at 16:15, then pick up Sophie at 17:30. Her appointment moved to 16:30.
          </CardDescription>
        </CardHeader>
        <CardContent className="flex items-center gap-2 px-4 text-[0.8125rem] text-ink-3">
          <HeartHandshake className="size-3.5 shrink-0" strokeWidth={1.75} />
          Emma isn't asked again. She covered 3 of the last 4.
        </CardContent>
        <CardFooter className="gap-2 px-4">
          {approved ? (
            <Badge variant="outline" className="h-8 rounded-full border-transparent bg-fix-soft px-3 text-[0.875rem] text-fix-ink">
              <Check strokeWidth={2.5} />
              Approved
            </Badge>
          ) : (
            <>
              <Button size="sm" tabIndex={-1} className="h-8 rounded-full px-4 text-sm">
                Approve
              </Button>
              <Button size="sm" tabIndex={-1} variant="ghost" className="h-8 rounded-full px-3 text-sm text-ink-2">
                Decline
              </Button>
            </>
          )}
          <span className="ml-auto flex items-center gap-1.5 text-[0.8125rem] text-ink-3">
            <Person name="William" fixed={approved} />
            <Person name="Ellie" fixed />
          </span>
        </CardFooter>
      </Card>
    </div>
  );
}
