import { useState } from "react";
import { Lock } from "lucide-react";
import { cn } from "@/lib/utils";
import { useCycle } from "./HowItWorks";
import { TypeLine } from "./LiveRun";
import { Heading } from "./Sections";
import { Persona } from "./Persona";

type Id = "sarah" | "sync" | "emma" | "sophie" | "william" | "ellie" | "clinic";
type EdgeKey = "attends" | "pickup" | "drives" | "clinicAt" | "covered" | "fix" | "newCover";

type Step = {
  tab: string;
  store: string;
  who: string;
  call: string;
  cypher: string;
  result: string;
  nodes: Id[];
  edges: EdgeKey[];
  tone?: "fix" | "fail" | "private";
};

/** Each step uses the real query from the repo (shortened where marked). */
const STEPS: Step[] = [
  {
    tab: "Match",
    store: "household",
    who: "coordinator",
    call: 'match("Sarah\'s meeting is running till 18:30")',
    cypher: `MATCH (c:Commitment)
SEARCH c IN (VECTOR INDEX commitment_title
  FOR $q LIMIT 50) SCORE AS score
MATCH (c)-[:AT]->(l:Location)
RETURN c.title, c.owner_id, score`,
    result: "Weekly sync, Sarah, 15:00 to 17:00",
    nodes: ["sarah", "sync"],
    edges: ["attends"],
  },
  {
    tab: "Cascade",
    store: "household",
    who: "coordinator",
    call: "find_cascade(weekly_sync)",
    cypher: `UNWIND $changed AS a
UNWIND $effective AS b
MATCH (ca:Commitment {id: a.id})-[:AT]->(la)
MATCH (cb:Commitment {id: b.id})-[:AT]->(lb)
OPTIONAL MATCH (la)-[ab:TRAVEL]->(lb)
WHERE a.owner_id = b.owner_id AND (overlap
  OR gap < ab.minutes)  // travel-aware
RETURN DISTINCT b.id`,
    result: "hop 1: Sophie's pickup. hop 2: Ellie's clinic",
    nodes: ["sarah", "sophie", "william", "ellie", "clinic"],
    edges: ["pickup", "drives", "clinicAt"],
    tone: "fail",
  },
  {
    tab: "Ask",
    store: "private/ellie  sealed",
    who: "ellie",
    call: "read_private()  classify == 'r'",
    cypher: `MATCH (c:Constraint)
RETURN c.commitment_uid, c.flexibility,
       c.alternatives_json  // unsealed only here`,
    result: "COUNTER 16:30. The reason never leaves this store",
    nodes: ["ellie", "clinic"],
    edges: ["clinicAt"],
    tone: "private",
  },
  {
    tab: "Fairness",
    store: "household",
    who: "fairness",
    call: "ledger(emma)",
    cypher: `MATCH (p:Person {id: $pid})-[c:COVERED_FOR]->()
WHERE c.date <= date($today)
RETURN sum(c.cost * 2.0 ^
  (-duration.inDays(c.date, date($today)).days
   / $half_life)) AS load`,
    result: "Emma covered 3 times in 28 days. Skip her",
    nodes: ["emma", "sarah"],
    edges: ["covered"],
  },
  {
    tab: "Sandbox",
    store: ":memory:",
    who: "sandbox",
    call: "check(plan)  on a throwaway copy",
    cypher: `MATCH (c:Commitment)-[:FOR]->
      (d:Person {is_dependent: true})
OPTIONAL MATCH (c)-[:REQUIRES]->(p:Person)
OPTIONAL MATCH (other:Commitment
  {owner_id: p.id})
...  // validate/unattended_dependent.cypher`,
    result: "4 of 4 rules pass. The copy is thrown away",
    nodes: ["william", "sophie", "ellie", "clinic"],
    edges: ["fix", "drives", "clinicAt"],
    tone: "fix",
  },
  {
    tab: "Apply",
    store: "household  one transaction",
    who: "coordinator",
    call: "apply(plan)  after William and Ellie approve",
    cypher: `MATCH (a:Person {id: $absorber}),
      (b:Person {id: $original})
CREATE (a)-[:COVERED_FOR
  {date: date($day), cost: $cost,
   run_id: $run_id}]->(b)`,
    result: "Committed. William's cover is in the ledger",
    nodes: ["william", "sarah", "sophie"],
    edges: ["fix", "newCover"],
    tone: "fix",
  },
  {
    tab: "Without a graph",
    store: "none, flat text",
    who: "assistant",
    call: 'prompt("calendar.txt: Who picks up Sophie?")',
    cypher: `15:00-17:00  Weekly sync (Sarah)
17:00-18:00  Clinic (Ellie)
17:30        School ends (Sophie)
16:00        William free
// no edges: nobody knows William drives Ellie`,
    result: "William picks up Sophie. Ellie loses her ride",
    nodes: [],
    edges: [],
    tone: "fail",
  },
];

const W = 120;
const H = 42;
const POS: Record<Id, { x: number; y: number; kind: string; name: string }> = {
  sarah: { x: 16, y: 24, kind: "person", name: "Sarah" },
  sync: { x: 210, y: 10, kind: "event", name: "Weekly sync" },
  emma: { x: 16, y: 160, kind: "person", name: "Emma" },
  sophie: { x: 384, y: 112, kind: "person", name: "Sophie" },
  william: { x: 190, y: 172, kind: "person", name: "William" },
  ellie: { x: 200, y: 296, kind: "person", name: "Ellie" },
  clinic: { x: 384, y: 250, kind: "event", name: "Clinic" },
};
const EDGES: Record<EdgeKey, { from: Id; to: Id; label: string }> = {
  attends: { from: "sarah", to: "sync", label: "ATTENDS" },
  pickup: { from: "sarah", to: "sophie", label: "PICKS_UP" },
  drives: { from: "william", to: "ellie", label: "DRIVES" },
  clinicAt: { from: "ellie", to: "clinic", label: "ATTENDS" },
  covered: { from: "emma", to: "sarah", label: "COVERED_FOR x3" },
  fix: { from: "william", to: "sophie", label: "PICKS_UP" },
  newCover: { from: "william", to: "sarah", label: "COVERED_FOR" },
};
const mid = (id: Id) => ({ x: POS[id].x + W / 2, y: POS[id].y + H / 2 });

function GraphPane({ step }: { step: Step }) {
  const flat = step.nodes.length === 0;
  const lit = new Set<string>(step.nodes);
  const litEdges = new Set<string>(step.edges);
  const shownEdges = (Object.keys(EDGES) as EdgeKey[]).filter(
    (k) => litEdges.has(k) || (k !== "fix" && k !== "newCover"),
  );

  return (
    <svg viewBox="0 0 520 352" className="h-full w-full">
      <defs>
        <pattern id="hood-dots" width="20" height="20" patternUnits="userSpaceOnUse">
          <circle cx="1" cy="1" r="1" fill="var(--line)" />
        </pattern>
      </defs>
      <rect width="520" height="352" fill="url(#hood-dots)" />
      {!flat &&
        shownEdges.map((key) => {
          const e = EDGES[key];
          const a = mid(e.from);
          const b = mid(e.to);
          const on = litEdges.has(key);
          const fix = on && (key === "fix" || key === "newCover" || (step.tone === "fix" && key !== "covered"));
          const broken = key === "pickup" && step.tab !== "Match";
          return (
            <g key={key} className="edge">
              <line
                x1={a.x}
                y1={a.y}
                x2={b.x}
                y2={b.y}
                stroke={fix ? "var(--fix)" : on ? "var(--ink-2)" : "var(--line-strong)"}
                strokeWidth={on ? 2 : 1.25}
                strokeDasharray={broken ? "6 6" : undefined}
                opacity={on ? 1 : 0.16}
              />
              {on && (
              <text
                x={(a.x + b.x) / 2}
                y={(a.y + b.y) / 2 - 6}
                textAnchor="middle"
                className={cn("font-mono text-[10.5px]", fix ? "fill-fix-ink" : on ? "fill-ink-2" : "fill-ink-3")}
                stroke="var(--window)"
                strokeWidth={5}
                paintOrder="stroke"
              >
                {broken && on && !fix ? `${e.label}, broken` : e.label}
              </text>
              )}
            </g>
          );
        })}
      {(Object.keys(POS) as Id[]).map((id, i) => {
        const p = POS[id];
        const x = flat ? 20 + (i % 3) * 165 : p.x;
        const y = flat ? 40 + Math.floor(i / 3) * 110 : p.y;
        const on = lit.has(id);
        const fix = on && step.tone === "fix";
        const priv = on && step.tone === "private" && id === "ellie";
        return (
          <g key={id} className="edge" opacity={flat || on ? 1 : 0.22}>
            <rect
              x={x}
              y={y}
              width={W}
              height={H}
              rx={7}
              fill="var(--pane)"
              stroke={fix ? "var(--fix)" : on ? "var(--ink-2)" : "var(--line-strong)"}
              strokeWidth={on ? 1.5 : 1}
            />
            <text x={x + 10} y={y + 16} className="fill-ink-3 font-mono text-[10px]">
              {priv ? "sealed store" : p.kind}
            </text>
            <text x={x + 10} y={y + 32} className={cn("text-[13px]", fix ? "fill-fix-ink" : "fill-ink")}>
              {p.name}
              {id === "clinic" && !flat && (
                <tspan className="fill-ink-3"> {step.tone === "fix" ? "16:30" : "17:00"}</tspan>
              )}
            </text>
          </g>
        );
      })}
    </svg>
  );
}

export function Compare() {
  const { ref, step: auto } = useCycle<HTMLDivElement>(STEPS.length - 1, "view", 2600, 0);
  const [picked, setPicked] = useState<number | null>(null);
  const index = picked ?? auto;
  const step = STEPS[index];

  return (
    <section id="hood" aria-labelledby="hood-title" className="scroll-mt-20 pt-16 pb-24">
      <Heading id="hood-title" title="Under the hood, every step is a graph query." rest="Real Cypher from the repo, on Relate: the household graph, sealed private stores, and a throwaway sandbox per plan." />

      <div ref={ref} className="mt-12 overflow-hidden rounded-2xl border border-line bg-window">
        <div role="tablist" aria-label="Steps" className="flex flex-wrap gap-1 border-b border-line p-2">
          {STEPS.map((s, i) => (
            <button
              key={s.tab}
              type="button"
              role="tab"
              aria-selected={i === index}
              onClick={() => setPicked(i)}
              className={cn(
                "h-9 rounded-lg px-3 text-[0.8125rem] transition-colors",
                i === index ? "bg-raised text-ink" : "text-ink-3 hover:text-ink-2",
              )}
            >
              {s.tab}
            </button>
          ))}
        </div>

        <div data-ui className="grid grid-cols-1 lg:grid-cols-[minmax(0,0.9fr)_minmax(0,1.1fr)_minmax(0,1.25fr)]">
          <div className="flex flex-col gap-3 border-b border-line p-5 lg:border-r lg:border-b-0">
            <p className="text-[0.8125rem] text-ink-3">Agent</p>
            <p className="font-mono text-[0.8125rem] text-ink">
              <Persona who={step.who} className="mr-2 size-6 align-[-6px]" />
              <span className="text-ink-3">{step.who} › </span>
              <TypeLine key={`c${index}`} text={step.call} typing={picked === null} />
            </p>
            <div
              className={cn(
                "mt-auto rounded-xl px-4 py-3 text-[0.875rem]",
                step.tone === "fix" ? "bg-fix-soft text-fix-ink" : "bg-raised text-ink",
                step.tone === "fail" && "underline decoration-dashed underline-offset-4",
              )}
            >
              {step.tone === "private" && <Lock className="mr-1.5 inline size-3.5 align-[-2px]" strokeWidth={2} />}
              {step.result}
            </div>
          </div>

          <div className="flex flex-col border-b border-line lg:border-r lg:border-b-0">
            <div className="flex items-center justify-between px-5 pt-5">
              <p className="text-[0.8125rem] text-ink-3">{step.tab === "Without a graph" ? "Prompt" : "Cypher"}</p>
              <span className="rounded-md border border-line px-2 py-0.5 font-mono text-[0.75rem] text-ink-3">
                {step.store}
              </span>
            </div>
            <pre className="min-h-[15rem] overflow-hidden p-5 font-mono text-[0.75rem] leading-[1.7] whitespace-pre-wrap text-ink-2">
              {step.cypher}
            </pre>
          </div>

          <div className="flex flex-col">
            <div className="flex items-center justify-between px-5 pt-5">
              <p className="text-[0.8125rem] text-ink-3">Graph</p>
              <span className="num font-mono text-[0.75rem] text-ink-3">
                {step.nodes.length ? `${step.nodes.length} nodes matched` : "no relationships"}
              </span>
            </div>
            <div aria-hidden className="h-[22rem] p-3">
              <GraphPane step={step} />
            </div>
          </div>
        </div>
      </div>
    </section>
  );
}
