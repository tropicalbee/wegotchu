import { useEffect, useState } from "react";
import { Check, X } from "lucide-react";
import { Badge } from "@/components/ui/badge";
import { Skeleton } from "@/components/ui/skeleton";
import { cn } from "@/lib/utils";
import { LogoMark } from "../landing/Logo";
import { Persona } from "../landing/Persona";
import api, { type Api } from "./api";
import { compareModel, type ComparisonRun, type Rule, type Side as ComparisonSide } from "./compareModel";
import type { GraphData } from "./runModel";
import type { RunItem, ThreadItem } from "./threadModel";
import { message } from "./useOnboarding";

function Rules({ rules }: { rules: Rule[] }) {
  return (
    <ul className="divide-y divide-line">
      {rules.map((rule) => (
        <li key={rule.id} className="py-2.5">
          <p className="flex items-center gap-2.5 text-body">
            {rule.ok ? <Check className="size-4 shrink-0 text-ink-3" strokeWidth={2.25} aria-label="Pass" /> : <X className="size-4 shrink-0 text-ink" strokeWidth={2.5} aria-label="Fail" />}
            <span className={rule.ok ? "text-ink-2" : "text-ink"}>{rule.label}</span>
            {!rule.ok && <Badge variant="outline" className="ml-auto h-6 rounded-full border-dashed border-ink-2 px-2.5 text-caption text-ink">Broken</Badge>}
          </p>
          {rule.note && <p className="mt-1 pl-[1.625rem] text-caption text-ink-2">{rule.note}</p>}
        </li>
      ))}
    </ul>
  );
}

function Label({ children }: { children: React.ReactNode }) {
  return <p className="text-caption text-ink-3">{children}</p>;
}

function Side({ side, disruption }: { side: ComparisonSide; disruption: string }) {
  const graph = side.mode === "graph";
  const title = graph ? "wegotchu" : "A family calendar AI";
  return (
    <section aria-label={title} className="flex w-full min-w-0 flex-col">
      <header className="flex items-center gap-2.5">
        <Persona who={graph ? "coordinator" : "cascade"} className="size-5" />
        <h2 className="text-title font-semibold tracking-[-0.01em] text-ink">{title}</h2>
      </header>
      {"missing" in side ? <p className="mt-5 text-body text-ink-2">No baseline for this run</p> : <>
        <p className="mt-2 text-caption text-ink-3">{side.provider} · {side.model}</p>
        <div className="mt-5">
          <Label>{graph ? "With the household graph" : "Same model, flat calendar text, same checks"}</Label>
          <div className="mt-2 min-h-[6rem] rounded-xl border border-line bg-paper px-4 py-3 text-body text-ink-2">{disruption}</div>
        </div>
        <div className="mt-6">
          <Label>Its answer</Label>
          {side.changes.length ? <ul className="mt-1.5 space-y-2 text-title leading-snug font-medium text-ink">{side.changes.map((change, index) => <li key={index}>{change}</li>)}</ul> : <p className="mt-1.5 text-ink-2">{side.nothing ? "It said nothing has to change." : "No plan returned"}</p>}
        </div>
        {!side.nothing && <div className="mt-6 mb-5">
          <Label>Checked in a copy of the household, same five rules</Label>
          <div className="mt-1"><Rules rules={side.rules} /></div>
        </div>}
        {side.rules.length > 0 && <p className={cn("mt-auto flex items-center gap-2 rounded-xl px-4 py-3.5 text-body font-medium", side.rules.every((rule) => rule.ok) ? "bg-fix-soft text-fix-ink" : "border border-dashed border-ink-2 text-ink")}>
          {side.rules.every((rule) => rule.ok) ? <Check className="size-4 shrink-0" strokeWidth={2.5} /> : <X className="size-4 shrink-0" strokeWidth={2.5} />}
          {side.rules.every((rule) => rule.ok) ? "Passes all five checks" : `Breaks ${side.rules.filter((rule) => !rule.ok).length} of five checks`}
        </p>}
      </>}
    </section>
  );
}

type Loaded = { graph: ComparisonRun; baseline: ComparisonRun | null; household: GraphData };

export function CompareRun({ client = api, runId }: { client?: Api; runId?: string }) {
  const [loaded, setLoaded] = useState<Loaded | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState("");
  useEffect(() => {
    let active = true;
    setLoading(true);
    setLoaded(null);
    setError("");
    async function load() {
      let id = runId;
      if (!id) {
        const page = await client.get<{ items: ThreadItem[] }>("/thread");
        id = page.items.filter((item): item is RunItem => item.kind === "run").sort((a, b) => Date.parse(b.ts) - Date.parse(a.ts))[0]?.run_id;
      }
      if (!id) return null;
      const [graph, household] = await Promise.all([
        client.get<ComparisonRun>(`/runs/${encodeURIComponent(id)}`),
        client.get<GraphData>("/household/graph"),
      ]);
      const baseline = graph.baseline_run_id ? await client.get<ComparisonRun>(`/runs/${encodeURIComponent(graph.baseline_run_id)}`) : null;
      return { graph, baseline, household };
    }
    void load().then((result) => { if (active) setLoaded(result); }, (failure) => { if (active) setError(message(failure)); }).finally(() => { if (active) setLoading(false); });
    return () => { active = false; };
  }, [client, runId]);
  const disruption = loaded?.graph.disruption?.text ?? "Calendar change";
  const sides = loaded ? compareModel(loaded.graph, loaded.baseline, loaded.household).sides : [];
  return (
    <div className="flex min-h-dvh items-start justify-center bg-paper px-0 py-0 sm:px-6 sm:py-10">
      <div className="w-full max-w-[72rem] overflow-hidden border-line sm:rounded-xl sm:border bg-window shadow-[inset_0_1px_0_var(--window-highlight),0_40px_120px_-40px_var(--window-shadow)]">
        <div className="flex h-11 items-center gap-3 border-b border-line px-4 text-body">
          <LogoMark className="size-4 text-ink-2" />
          <a href="/app/fixes" className="text-ink-3 hover:text-ink">Fixes</a>
          <span className="text-ink-3">/</span>
          <span className="truncate text-ink">Side by side</span>
        </div>
        <div className="border-b border-line px-5 py-6 sm:px-8">
          <p className="text-caption text-ink-3">The same change, the same model, the same checks</p>
          <h1 className="mt-1.5 text-heading leading-tight font-semibold tracking-[-0.02em] text-ink">{loaded ? disruption : "Compare with flat calendar"}</h1>
        </div>
        {loading ? <div role="status" aria-busy="true" aria-label="Loading the comparison" className="grid grid-cols-1 gap-6 px-5 py-7 sm:px-8 md:grid-cols-2"><Skeleton className="h-64 rounded-xl" /><Skeleton className="h-64 rounded-xl" /></div> : error ? <p role="alert" className="px-8 py-7 text-ink-2">{error}</p> : !loaded ? <p className="px-8 py-7 text-ink-2">No runs yet. <a href="/app" className="underline">Open the family thread</a></p> : <div className="grid grid-cols-1 md:grid-cols-[minmax(0,1fr)_1px_minmax(0,1fr)]">
          <div className="flex px-5 py-7 sm:px-8"><Side side={sides[0]} disruption={disruption} /></div>
          <div aria-hidden className="hidden bg-line md:block" />
          <div className="flex border-t border-line px-5 py-7 sm:px-8 md:border-t-0"><Side side={sides[1]} disruption={disruption} /></div>
        </div>}
      </div>
    </div>
  );
}
