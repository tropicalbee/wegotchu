import { Skeleton } from "@/components/ui/skeleton";
import { Check, ShieldCheck, X } from "lucide-react";
import { cn } from "@/lib/utils";
import { box, placeLabels } from "./labels";
import { chosenPlan, nameOf, paneEdges, people, planTitle, planVerdict, runDay, type GraphData, type PaneEdge, type RunDetail } from "./runModel";

const W = 360;
const H = 320;

function spots(count: number): [number, number][] {
  if (count === 1) return [[W / 2, H / 2]];
  const r = Math.min(W, H) / 2 - 48;
  return Array.from({ length: count }, (_, i) => {
    const a = -Math.PI / 2 + (2 * Math.PI * i) / count;
    return [W / 2 + r * Math.cos(a), H / 2 - 6 + r * Math.sin(a)];
  });
}

const spoken = (edge: PaneEdge, from: string, to: string) => {
  const state = edge.state === "broken" ? `broken, hop ${edge.hop ?? 1}` : edge.state === "fixed" ? "fixed" : edge.state === "planned" ? "proposed" : "as planned";
  return `${edge.label}: ${from} for ${to}, ${state}`;
};

/** The household as Relate holds it, people only: who covers whom on the run's day, with the run's breaks and fix. */
export function HouseholdGraph({ graph, detail }: { graph: GraphData; detail: RunDetail | null }) {
  const list = people(graph);
  const edges = paneEdges(graph, detail, runDay(graph, detail));
  const at = new Map(list.map((p, i) => [p.id, spots(list.length)[i]]));
  const lit = new Set(edges.filter((e) => e.state === "fixed").flatMap((e) => [e.from, e.to]));
  const label = "font-mono text-[10.5px]";
  const drawn = edges.filter((e) => at.has(e.from) && at.has(e.to));
  const words = drawn.map((e) => (e.state === "broken" ? `${e.label}, broken` : e.label));
  // Circles and names are taken first; 6.6 is a generous width for one 12px letter.
  const taken = list.flatMap((p) => {
    const [x, y] = at.get(p.id)!;
    return [box(x, y, 40, 40), box(x, y + 33, p.name.length * 6.6 + 4, 14)];
  });
  const places = placeLabels(drawn.map((e, i) => ({ from: at.get(e.from)!, to: at.get(e.to)!, text: words[i] })), taken, W, H, 10.5);
  return (
    <figure className="m-0 h-full">
      <svg viewBox={`0 0 ${W} ${H}`} className="h-full w-full" aria-hidden>
        {drawn.map((edge) => {
          const a = at.get(edge.from)!;
          const b = at.get(edge.to)!;
          const fixed = edge.state === "fixed";
          return (
            <line
              key={edge.key}
              x1={a[0]} y1={a[1]} x2={b[0]} y2={b[1]}
              stroke={fixed ? "var(--fix)" : edge.state === "broken" ? "var(--ink-2)" : edge.state === "planned" ? "var(--ink-2)" : "var(--line-strong)"}
              strokeWidth={fixed ? 2.25 : edge.state === "broken" ? (edge.hop && edge.hop > 1 ? 2 : 1.5) : 1.25}
              strokeDasharray={edge.state === "broken" ? "5 5" : undefined}
            />
          );
        })}
        {/* Words come after every line, so a crossing line never strikes one through. */}
        {drawn.map((edge, i) => {
          const spot = places[i];
          return spot && (
            <text key={edge.key} x={spot.x} y={spot.y} textAnchor="middle" dominantBaseline="central" transform={`rotate(${spot.angle.toFixed(1)} ${spot.x} ${spot.y})`} stroke="var(--window)" strokeWidth={3} paintOrder="stroke" className={cn(label, edge.state === "fixed" ? "fill-fix-ink" : "fill-ink-3")}>
              {words[i]}
            </text>
          );
        })}
        {list.map((p) => {
          const spot = at.get(p.id);
          if (!spot) return null;
          const [x, y] = spot;
          const on = lit.has(p.id);
          return (
            <g key={p.id}>
              <circle cx={x} cy={y} r={19} fill="var(--window)" />
              <circle cx={x} cy={y} r={19} fill={on ? "rgba(127,181,166,0.14)" : "var(--raised)"} stroke={on ? "var(--fix)" : "var(--line-strong)"} strokeWidth={1.5} />
              <text x={x} y={y + 5} textAnchor="middle" className={cn("text-[13px] font-medium", on ? "fill-fix-ink" : "fill-ink")}>
                {p.name.charAt(0).toUpperCase()}
              </text>
              <text x={x} y={y + 37} textAnchor="middle" className="fill-ink-2 text-[12px]">
                {p.name}
              </text>
            </g>
          );
        })}
      </svg>
      <figcaption className="sr-only">
        <ul>
          {edges.length === 0 && <li>No one is covering anyone on this day.</li>}
          {edges.map((edge) => (
            <li key={edge.key}>{spoken(edge, nameOf(list, edge.from), nameOf(list, edge.to))}</li>
          ))}
        </ul>
      </figcaption>
    </figure>
  );
}

/** Right pane: the live graph, then every plan the run tried in a sandbox and why each won or lost. */
export function GraphPane({ graph, detail }: { graph: GraphData | null; detail: RunDetail | null }) {
  const plans = detail?.plans ?? [];
  const chosen = chosenPlan(detail);
  const list = graph ? people(graph) : [];
  return (
    <aside aria-label="Household graph" className="hidden min-h-0 flex-col border-l border-line xl:flex">
      <div className="flex h-11 shrink-0 items-center justify-between border-b border-line px-4">
        <span className="text-body text-ink">Household graph</span>
        <span className="text-caption text-ink-3">Live from Relate</span>
      </div>
      <div className="h-[19rem] shrink-0 px-3 pt-3">
        {graph ? <HouseholdGraph graph={graph} detail={detail} /> : <Skeleton role="status" aria-busy="true" aria-label="Loading the household graph" className="size-full rounded-xl" />}
      </div>
      <div className="min-h-0 flex-1 overflow-y-auto border-t border-line px-4 py-4 [scrollbar-width:none]">
        <p className="text-caption text-ink-3">Plans tried in a sandbox copy</p>
        <p className="mt-0.5 text-caption text-ink-3">
          Each one in its own throwaway Relate graph (<code className="font-mono text-ink-2">:memory:</code>)
        </p>
        {plans.length === 0 ? (
          <p className="mt-2.5 text-caption text-ink-3">{detail ? detail.status === "running" ? "No plans tried yet." : "This fix tried no plans." : "No fixes yet. Start with @wegotchu to tell us what changed."}</p>
        ) : (
          <ul className="mt-2.5 flex flex-col gap-2">
            {plans.map((plan) => {
              const verdict = planVerdict(plan, chosen, list);
              return (
                <li key={plan.plan_id} className={cn("rounded-xl border px-3.5 py-3", verdict.ok ? "border-[var(--fix-edge)] bg-fix-soft" : "border-line bg-pane")}>
                  <p className={cn("text-body leading-snug", verdict.ok ? "text-ink" : "text-ink-2")}>{graph ? planTitle(plan, graph) : "..."}</p>
                  <p className={cn("mt-1 flex items-center gap-1.5 text-caption", verdict.ok ? "text-fix-ink" : "text-ink-3")}>
                    {verdict.ok ? <Check className="size-3.5" strokeWidth={2.5} /> : <X className="size-3.5" strokeWidth={2} />}
                    {verdict.text}
                  </p>
                </li>
              );
            })}
          </ul>
        )}
        {chosen && (
          <p className="mt-4 flex items-center gap-1.5 text-caption text-ink-3">
            <ShieldCheck className="size-3.5" strokeWidth={1.75} />
            {chosen.violations.length === 0 ? "Every rule passes for the chosen plan" : `${chosen.violations.length} rule problems in the chosen plan`}
          </p>
        )}
      </div>
    </aside>
  );
}
