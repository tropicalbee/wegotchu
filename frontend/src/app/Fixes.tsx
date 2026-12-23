import { useEffect, useRef, useState } from "react";
import { ArrowRight, CalendarClock, CircleDashed, GitBranch, Unlink } from "lucide-react";
import { Badge } from "@/components/ui/badge";
import { Skeleton } from "@/components/ui/skeleton";
import { cn } from "@/lib/utils";
import { Persona } from "../landing/Persona";
import api, { type Api } from "./api";
import { threadVersion, useRunPane } from "./Desktop";
import { GraphPane } from "./GraphPane";
import { box, placeLabels } from "./labels";
import { LaptopShell } from "./LaptopShell";
import { go } from "./navigation";
import { PlanCard } from "./PlanCard";
import { PlanNotes } from "./PlanNotes";
import { breakLines, careOf, chosenPlan, clock, commitments, nameOf, people, type GraphData, type RunDetail } from "./runModel";
import { nothingToAsk, type Card, type RunItem, type ThreadItem } from "./threadModel";
import { peek, register, store } from "./screenCache";
import { useThread } from "./useThread";
import { message } from "./useOnboarding";

/** One fix as a person reads it, built from the thread's run, its plan card and GET /runs/{id}. */
export type Fix = {
  id: string; said: string; by: string; byId: string | null; when: string; ts: string;
  title: string; outcome: string; status: "waiting" | "fixed" | "open";
  /** The repair as three people: who it fell to, who took it over, and who it was for. */
  repair: { from: string; to: string; toId: string; forWhom: string; edge: string } | null;
  waiting: string[];
};

const when = (iso: string) => {
  const at = new Date(iso);
  if (Number.isNaN(at.getTime())) return "";
  const today = new Date();
  const time = at.toLocaleTimeString(undefined, { hour: "2-digit", minute: "2-digit", hour12: false });
  return at.toDateString() === today.toDateString() ? `Today ${time}` : at.toLocaleDateString(undefined, { weekday: "short", day: "numeric", month: "short" });
};

export function describeFix(run: RunItem, detail: RunDetail | null, card: Card | null, graph: GraphData | null): Fix {
  const chosen = chosenPlan(detail);
  // A plan nobody can answer any more is not waiting on anyone.
  const over = Boolean(card && (card.outdated || card.cancelled || card.closed || card.expired || card.superseded || card.state === "rejected"));
  const status: Fix["status"] = chosen?.applied || card?.applied ? "fixed" : chosen && !over ? "waiting" : "open";
  let repair: Fix["repair"] = null;
  const handed = chosen?.changes.find((change) => change.kind === "reassign" && change.to_person_id);
  if (graph && handed?.to_person_id) {
    const list = people(graph);
    const commitment = commitments(graph).get(handed.commitment_id);
    const owner = detail?.disruption ? commitments(graph).get(detail.disruption.commitment_id)?.owner_id : null;
    const forId = careOf(graph, handed.commitment_id).for;
    repair = {
      from: nameOf(list, owner ?? run.reporter_id), to: nameOf(list, handed.to_person_id), toId: handed.to_person_id,
      forWhom: forId ? nameOf(list, forId) : commitment?.title ?? "",
      edge: commitment ? `${commitment.title} ${clock(commitment.start)}`.trim() : "",
    };
  }
  // Runs started outside the thread (the demo data, the CLI) have no reporter; the person whose plan changed said it.
  const disrupted = graph && detail?.disruption ? commitments(graph).get(detail.disruption.commitment_id)?.owner_id : null;
  const by = run.reporter_name ?? (graph && disrupted ? nameOf(people(graph), disrupted) : "Someone");
  return {
    id: run.run_id, said: run.text, by, byId: run.reporter_id ?? disrupted ?? null, ts: run.ts, when: when(run.ts),
    title: card?.title ?? run.summary ?? (run.status === "running" ? "Looking for a fix" : "No fix found yet"),
    outcome: card?.outdated ? "The calendars changed, so this plan no longer fits." : card?.summary ?? (run.status === "running" ? "The agents are still talking." : nothingToAsk(run) ? "" : "Ask someone directly, or change the plan by hand."),
    status, repair,
    waiting: status === "waiting" ? (card?.approvals ?? []).filter((a) => !a.decision).map((a) => a.name) : [],
  };
}

type FixesData = { graph: GraphData; details: Record<string, RunDetail> };
/** The household graph and every run's detail, for the runs on the first page of the thread. */
export async function loadFixes(client: Api): Promise<FixesData> {
  const page = await client.get<{ items: ThreadItem[] }>("/thread");
  const ids = page.items.filter((item): item is RunItem => item.kind === "run").map((run) => run.run_id);
  const [graph, ...found] = await Promise.all([client.get<GraphData>("/household/graph"), ...ids.map((id) => client.get<RunDetail>(`/runs/${encodeURIComponent(id)}`))]);
  return { graph: graph as GraphData, details: Object.fromEntries((found as RunDetail[]).map((detail) => [detail.run_id, detail])) };
}
register("fixes", loadFixes);

/** The thread's runs as fixes, newest first, with each run's detail and the household graph to draw them. */
export function useFixes(client: Api) {
  const thread = useThread(client);
  const version = threadVersion(thread);
  const runs = thread.state.items.filter((item): item is RunItem => item.kind === "run");
  const [seed] = useState(() => peek<FixesData>(client, "fixes"));
  const [graph, setGraph] = useState<GraphData | null>(seed?.graph ?? null);
  const [details, setDetails] = useState<Record<string, RunDetail>>(seed?.details ?? {});
  const [error, setError] = useState("");
  const ids = runs.map((run) => run.run_id).join(",");
  const threadReady = useRef(false);
  threadReady.current = thread.state.status === "ready";
  useEffect(() => {
    let active = true;
    const list = ids ? ids.split(",") : [];
    Promise.all([client.get<GraphData>("/household/graph"), ...list.map((id) => client.get<RunDetail>(`/runs/${encodeURIComponent(id)}`))]).then(
      ([nextGraph, ...found]) => {
        if (!active) return;
        const fresh = Object.fromEntries((found as RunDetail[]).map((detail) => [detail.run_id, detail]));
        setGraph(nextGraph as GraphData);
        setDetails(fresh);
        // An empty id list before the thread has loaded is not an answer worth keeping.
        if (threadReady.current) store(client, "fixes", { graph: nextGraph as GraphData, details: fresh });
        setError("");
      },
      (failure) => { if (active) setError(message(failure)); },
    );
    return () => { active = false; };
  }, [client, ids, version]);
  const fixes = runs
    .map((run) => {
      const detail = details[run.run_id] ?? null;
      const chosen = chosenPlan(detail);
      const card = (chosen && thread.state.cards[chosen.plan_id]) || run.plan_ids.map((id) => thread.state.cards[id]).find(Boolean) || null;
      return describeFix(run, detail, card, graph);
    })
    .sort((a, b) => Date.parse(b.ts) - Date.parse(a.ts));
  return { thread, fixes, graph, details, error: error || thread.error, loading: thread.state.status === "loading" };
}

/**
 * One repair drawn as the household graph draws it: the link that broke dashed, the link that replaced it
 * solid. Eucalyptus only once the fix is applied; an open fix draws its proposal in ink.
 */
function Repair({ repair, fixed, large }: { repair: NonNullable<Fix["repair"]>; fixed: boolean; large?: boolean }) {
  const pos = { from: [26, 24], to: [26, 86], dep: [164, 55] } as const;
  const node = (key: keyof typeof pos, name: string, lit: boolean) => {
    const [x, y] = pos[key];
    return (
      <g>
        <circle cx={x} cy={y} r={13} fill="var(--pane)" stroke={lit ? "var(--fix)" : "var(--line-strong)"} strokeWidth={1.5} />
        {lit && <circle cx={x} cy={y} r={13} fill="rgba(127,181,166,0.14)" />}
        <text x={x} y={y + 4.5} textAnchor="middle" className={cn("text-[11px] font-medium", lit ? "fill-fix-ink" : "fill-ink-2")}>
          {name.charAt(0).toUpperCase()}
        </text>
      </g>
    );
  };
  const label = "fill-ink-3 font-mono text-[8.5px]";
  const [broken, edge] = placeLabels(
    [{ from: [39, 26], to: [151, 52], text: "broken" }, { from: [39, 84], to: [151, 58], text: repair.edge }],
    [box(...pos.from, 28, 28), box(...pos.to, 28, 28), box(...pos.dep, 28, 28), box(164, 81, repair.forWhom.length * 5.4 + 4, 12)],
    190, 110, 8.5,
  );
  const words = (spot: typeof edge) => spot && { x: spot.x, y: spot.y, textAnchor: "middle" as const, dominantBaseline: "central" as const, transform: `rotate(${spot.angle.toFixed(1)} ${spot.x} ${spot.y})` };
  return (
    <svg
      viewBox="0 0 190 110"
      className={cn("shrink-0", large ? "w-[14rem]" : "w-[10.5rem]")}
      role="img"
      aria-label={`${repair.from} could no longer do it; ${repair.to} ${fixed ? "covered" : "is asked to cover"} for ${repair.forWhom}${large && !edge ? `: ${repair.edge}` : ""}`}
    >
      <line x1={39} y1={26} x2={151} y2={52} stroke="var(--ink-3)" strokeWidth={1.25} strokeDasharray="4 4" />
      <line x1={39} y1={84} x2={151} y2={58} stroke={fixed ? "var(--fix)" : "var(--ink-2)"} strokeWidth={fixed ? 2 : 1.5} />
      {large && (
        <>
          {broken && <text {...words(broken)} className={label}>broken</text>}
          {edge && <text {...words(edge)} className={cn(label, fixed && "fill-fix-ink")}>{repair.edge}</text>}
        </>
      )}
      {node("from", repair.from, false)}
      {node("to", repair.to, fixed)}
      {node("dep", repair.forWhom, fixed)}
      <text x={164} y={84} textAnchor="middle" className="fill-ink-3 text-[9.5px]">{repair.forWhom}</text>
    </svg>
  );
}

function Who({ fix }: { fix: Fix }) {
  return (
    <span className="flex flex-wrap items-center gap-x-4 gap-y-1 text-caption whitespace-nowrap">
      <span className="flex items-center gap-1.5 text-ink-3">
        <Persona who={fix.byId ?? "agent"} className="size-4" />
        {fix.by} reported it
      </span>
      {fix.repair && fix.status !== "open" && (
        <span className={cn("flex items-center gap-1.5", fix.status === "fixed" ? "text-fix-ink" : "text-ink-2")}>
          <Persona who={fix.repair.toId} className="size-4" />
          {fix.status === "fixed" ? `${fix.repair.to}’s agent said yes` : `${fix.repair.to}’s agent was asked`}
        </span>
      )}
    </span>
  );
}

/** /app/fixes: every fix, the open ones first as full cards, then the fixed ones as rows. */
export function Fixes({ client = api }: { client?: Api }) {
  const { thread, fixes, error, loading } = useFixes(client);
  // A change that broke nothing is no trouble to list.
  const harmless = new Set(thread.state.items.flatMap((item) => item.kind === "run" && item.clear ? [item.run_id] : []));
  const open = fixes.filter((f) => f.status !== "fixed" && !harmless.has(f.id));
  const done = fixes.filter((f) => f.status === "fixed");
  const waiting = open.filter((f) => f.status === "waiting").length;
  const oldest = done.length ? done[done.length - 1].when : "";
  return (
    <LaptopShell active="Fixes" client={client} mainClassName="overflow-y-auto [scrollbar-width:none]">
      <div className="mx-auto w-full max-w-[44rem] px-8 pt-8 pb-12">
        <h1 className="text-heading font-semibold tracking-[-0.02em] text-ink">Fixes</h1>
        <div className="mt-1 text-body text-ink-3">
          {loading ? <Skeleton className="h-5 w-64" /> : fixes.length === 0 ? "Nothing has broken yet. When a plan changes, say so in the family thread." : [waiting && `${waiting} waiting on an answer`, done.length && `${done.length} fixed${oldest ? ` since ${oldest}` : ""}`].filter(Boolean).join(", ") || "Nothing is waiting on an answer."}
        </div>
        {loading && (
          <div role="status" aria-busy="true" aria-label="Loading the family's fixes" className="mt-6 flex flex-col gap-3">
            {[0, 1, 2].map((row) => <Skeleton key={row} className="h-11 rounded-xl" />)}
          </div>
        )}
        {error && <p role="alert" className="mt-4 text-body text-ink-2">{error}</p>}

        {open.map((fix) => (
          <a
            key={fix.id}
            href={`/app/fixes/${encodeURIComponent(fix.id)}`}
            onClick={(event) => go(event, `/app/fixes/${encodeURIComponent(fix.id)}`)}
            className="mt-6 flex items-center gap-7 rounded-2xl border border-line-strong bg-pane p-6 transition-colors hover:border-ink-3"
          >
            <span className="min-w-0 flex-1">
              <span className="flex items-baseline gap-3 text-caption text-ink-3">
                <span className="min-w-0 truncate">“{fix.said}”</span>
                <span className="num shrink-0">{fix.when}</span>
              </span>
              <span className="mt-2.5 block text-title leading-snug font-semibold tracking-[-0.015em] text-ink">{fix.title}</span>
              <span className="mt-1 block text-body text-ink-2">{fix.outcome}</span>
              <span className="mt-4 flex flex-col items-start gap-3">
                {fix.waiting.length > 0 && (
                  <Badge variant="outline" className="border-line-strong text-caption text-ink-2">
                    <CircleDashed className="size-3" strokeWidth={2} /> Waiting on {fix.waiting.join(" and ")}
                  </Badge>
                )}
                <Who fix={fix} />
              </span>
            </span>
            {fix.repair && <Repair repair={fix.repair} fixed={false} large />}
          </a>
        ))}

        {done.length > 0 && (
          <>
            <h2 className="mt-10 text-caption font-normal text-ink-3">Fixed</h2>
            <ol className="mt-2.5 flex flex-col">
              {done.map((fix) => (
                <li key={fix.id} className="border-b border-line last:border-b-0">
                  <a
                    href={`/app/fixes/${encodeURIComponent(fix.id)}`}
                    onClick={(event) => go(event, `/app/fixes/${encodeURIComponent(fix.id)}`)}
                    className="-mx-3 flex items-center gap-6 rounded-xl px-3 py-4 transition-colors hover:bg-raised/50"
                  >
                    {fix.repair && <Repair repair={fix.repair} fixed />}
                    <span className="min-w-0 flex-1">
                      <span className="flex items-baseline gap-3">
                        <span className="min-w-0 truncate text-body font-medium text-ink">{fix.title}</span>
                        <span className="num ml-auto shrink-0 text-caption text-ink-3">{fix.when}</span>
                      </span>
                      <span className="mt-0.5 block truncate text-caption text-ink-3">“{fix.said}”</span>
                      <span className="mt-2.5 block"><Who fix={fix} /></span>
                    </span>
                  </a>
                </li>
              ))}
            </ol>
          </>
        )}
      </div>
    </LaptopShell>
  );
}

function Tag({ tone, children }: { tone: "broken" | "hop"; children: React.ReactNode }) {
  return (
    <Badge variant="outline" className={cn("shrink-0 text-caption", tone === "broken" ? "border-dashed border-ink-2 text-ink" : "border-line-strong text-ink-2")}>
      {children}
    </Badge>
  );
}

/** "Why not Nikhil?": the provenance path the graph holds for that person, asked on demand. */
function AskWhy({ client, runId, person }: { client: Api; runId: string; person: { id: string; name: string } }) {
  const [answer, setAnswer] = useState("");
  const [pending, setPending] = useState(false);
  const ask = async () => {
    setPending(true);
    try {
      const reply = await client.get<{ path_text: string }>(`/runs/${encodeURIComponent(runId)}/why/${encodeURIComponent(person.id)}`);
      setAnswer(reply.path_text || "The graph has no record of asking them.");
    } catch (failure) {
      setAnswer(message(failure));
    } finally {
      setPending(false);
    }
  };
  return (
    <li className="flex flex-col gap-1">
      <button type="button" onClick={() => void ask()} disabled={pending} aria-expanded={Boolean(answer)} className="inline-flex items-center gap-1 self-start text-ink-2 hover:text-ink disabled:opacity-50">
        Why not {person.name}?
        <ArrowRight className="size-3.5" strokeWidth={2} />
      </button>
      {answer && <p className="max-w-[36rem] text-ink-3">{answer}</p>}
    </li>
  );
}

/** /app/fixes/<run>: one fix in full, from the disruption to the plan everyone has to agree to. */
export function FixDetail({ client = api, runId }: { client?: Api; runId: string }) {
  const { thread, fixes, graph, details, error } = useFixes(client);
  const pane = useRunPane(client, runId, threadVersion(thread));
  const fix = fixes.find((f) => f.id === runId);
  const detail = details[runId] ?? pane.detail;
  const list = graph ? people(graph) : [];
  const chosen = chosenPlan(detail);
  const card = chosen ? thread.state.cards[chosen.plan_id] : undefined;
  const others = [...new Set((detail?.plans ?? []).filter((plan) => plan !== chosen).flatMap((plan) => plan.changes.map((c) => c.to_person_id).filter((id): id is string => Boolean(id))))]
    .filter((id) => !chosen?.changes.some((c) => c.to_person_id === id))
    .map((id) => ({ id, name: nameOf(list, id) }));
  const speaker = (agent: string) => (agent === "coordinator" ? "coordinator" : nameOf(list, agent.split(":")[0]));
  const disruption = detail?.disruption;
  return (
    <LaptopShell
      active="Fixes"
      client={client}
      mainClassName="overflow-y-auto [scrollbar-width:none]"
      crumb={
        <>
          <a href="/app/fixes" onClick={(event) => go(event, "/app/fixes")} className="text-ink-3 hover:text-ink">Fixes</a>
          <span className="text-ink-3">/</span>
          <span className="truncate text-ink">{fix ? `“${fix.said}”` : "One fix"}</span>
        </>
      }
      aside={<GraphPane graph={pane.graph} detail={pane.detail} />}
    >
      <div className="mx-auto flex w-full max-w-[44rem] flex-col gap-3.5 px-8 pt-7 pb-12 text-body leading-snug">
        {error && <p role="alert" className="text-body text-ink-2">{error}</p>}
        {!detail && !error && (
          <div role="status" aria-busy="true" aria-label="Loading this fix" className="flex flex-col gap-3.5">
            <Skeleton className="h-6 w-3/4" />
            <Skeleton className="h-5 w-2/3" />
            <Skeleton className="h-28 rounded-lg" />
            <Skeleton className="h-40 rounded-xl" />
          </div>
        )}
        {detail && (
          <>
            <div className="flex items-start gap-3">
              <CalendarClock className="mt-0.5 size-4 shrink-0 text-ink-2" strokeWidth={1.75} />
              <div className="min-w-0">
                <h1 className="text-ink">
                  <span className="font-medium">{fix?.by ?? "Someone"}</span>: {disruption?.text ?? fix?.said}
                </h1>
                {disruption && (
                  <p className="num mt-0.5 text-body text-ink-3">
                    Matched to {disruption.title}
                    {disruption.new_end ? `, now ends ${clock(disruption.new_end)}` : disruption.new_start ? `, now starts ${clock(disruption.new_start)}` : ""}.
                  </p>
                )}
              </div>
            </div>
            {breakLines(detail).map((b) => (
              <div key={`${b.commitment_id}:${b.hop}`} className="flex items-start gap-3">
                {b.hop > 1 ? <GitBranch className="mt-0.5 size-4 shrink-0 text-ink-2" strokeWidth={1.75} /> : <Unlink className="mt-0.5 size-4 shrink-0 text-ink-2" strokeWidth={1.75} />}
                <p className="min-w-0 flex-1 text-ink">{b.title}: {b.reasons.join("; ")}</p>
                <Tag tone={b.hop > 1 ? "hop" : "broken"}>{b.hop > 1 ? `Hop ${b.hop}` : "Broken"}</Tag>
              </div>
            ))}

            {(detail.messages ?? []).length > 0 && (
              <div className="mt-1 rounded-lg border border-line bg-pane p-3.5 font-mono text-caption leading-[1.75]" aria-label="What the agents said">
                {(detail.messages ?? []).map((line) => (
                  <div key={line.id} className="grid grid-cols-[3rem_6.25rem_minmax(0,1fr)] gap-x-2">
                    <samp className="num text-ink-3">{clock(line.ts)}</samp>
                    <samp className={cn("flex items-center gap-1.5 self-start truncate", line.kind === "accept" ? "text-fix-ink" : "text-ink-3")}>
                      <Persona who={line.from_agent === "coordinator" ? "agent" : line.from_agent.split(":")[0]} className="size-4 shrink-0" />
                      {speaker(line.from_agent)}
                    </samp>
                    <samp className={cn("min-w-0", line.kind === "accept" ? "text-fix-ink" : "text-ink")}>{line.public_text}</samp>
                  </div>
                ))}
              </div>
            )}

            {card ? (
              <div className="mt-2">
                <PlanCard timezone={thread.member?.timezone} card={card} viewerId={thread.member?.person_id ?? ""} wide pending={thread.pending[card.plan_id]} downloading={thread.pending.download} failed={thread.failed[card.plan_id]} approve={thread.approve} decline={thread.decline} apply={thread.apply} cancel={thread.cancel} download={thread.download} />
                <PlanNotes client={thread.client} leftOut={thread.leftOut === card.plan_id} nudge={thread.nudge === card.plan_id} />
              </div>
            ) : (
              chosen ? <Skeleton role="status" aria-busy="true" aria-label="Loading the plan" className="mt-2 h-40 rounded-xl" /> : <p className="mt-2 text-body text-ink-3">{thread.state.items.some((item) => item.kind === "run" && item.run_id === runId && nothingToAsk(item)) ? fix?.title : "No plan worked for everyone. Ask someone directly, or change the plan by hand."}</p>
            )}

            {others.length > 0 && (
              <nav className="mt-2 text-caption" aria-label="Ask why">
                <span className="text-ink-3">Ask why</span>
                <ul className="mt-2 flex flex-col gap-2">
                  {others.map((person) => <AskWhy key={person.id} client={client} runId={runId} person={person} />)}
                </ul>
              </nav>
            )}
          </>
        )}
      </div>
    </LaptopShell>
  );
}
