import { useEffect, useState } from "react";
import { ArrowRight, HeartHandshake } from "lucide-react";
import { Skeleton } from "@/components/ui/skeleton";
import { cn } from "@/lib/utils";
import api, { type Api } from "./api";
import { Face, LaptopShell } from "./LaptopShell";
import { load as cached, peek, register } from "./screenCache";
import { message } from "./useOnboarding";

type Person = { person_id: string | null; name: string; load: number; covered: number; total: number; overloaded: boolean };
type Cover = { date: string; by: string; for: string; reason: string | null };
type Ledger = { window_days: number; half_life_days: number; people: Person[]; history: Cover[] };

const day = (iso: string) =>
  new Date(`${iso}T12:00:00`).toLocaleDateString(undefined, { weekday: "short", day: "numeric", month: "short" });

function Loads({ people }: { people: Person[] }) {
  const top = Math.max(1, ...people.map((p) => p.load));
  return (
    <ul className="mt-6 flex flex-col">
      {people.map((p) => (
        <li key={p.name} className="grid grid-cols-[9rem_minmax(0,1fr)_7rem] items-center gap-4 border-b border-line py-3.5">
          <span className="flex items-center gap-2.5">
            <Face name={p.name} />
            <span className="text-[0.9375rem] text-ink">{p.name}</span>
          </span>
          <span className="relative h-1.5 overflow-hidden rounded-full bg-line" aria-hidden>
            <span
              className={cn("absolute inset-y-0 left-0 rounded-full", p.overloaded ? "bg-ink-2" : "bg-ink-3")}
              style={{ width: `${(p.load / top) * 100}%` }}
            />
          </span>
          <span className="text-right">
            <span className="num block text-[0.875rem] text-ink-2 tabular-nums">
              {p.covered} of {p.total}
            </span>
            {p.overloaded && <span className="block text-[0.75rem] text-ink-3">Gets a break</span>}
          </span>
        </li>
      ))}
    </ul>
  );
}

function History({ covers }: { covers: Cover[] }) {
  return (
    <ol className="mt-4 flex flex-col">
      {covers.map((c, i) => (
        <li key={`${c.date}-${c.by}-${i}`} className="grid grid-cols-[7rem_minmax(0,1fr)] gap-4 border-b border-line py-3">
          <span className="num text-[0.8125rem] text-ink-3">{day(c.date)}</span>
          <span className="min-w-0">
            <span className="block text-[0.9375rem] text-ink">
              {c.by} covered for {c.for}
            </span>
            {c.reason && <span className="block truncate text-[0.8125rem] text-ink-3">{c.reason}</span>}
          </span>
        </li>
      ))}
    </ol>
  );
}

export const loadCovered = (client: Api) => client.get<Ledger>("/ledger");
register("covered", loadCovered);

/** Fairness over time: who has been absorbing the family's broken plans, and who gets a break next. */
export function WhoCovered({ client = api }: { client?: Api }) {
  const [ledger, setLedger] = useState<Ledger | null>(() => peek<Ledger>(client, "covered") ?? null);
  const [error, setError] = useState("");
  useEffect(() => {
    let active = true;
    cached(client, "covered", loadCovered).then(
      (value) => { if (active) { setLedger(value); setError(""); } },
      (failure) => { if (active) setError(message(failure)); },
    );
    return () => { active = false; };
  }, [client]);
  const resting = ledger?.people.filter((p) => p.overloaded) ?? [];

  return (
    <LaptopShell active="Who covered" client={client} mainClassName="overflow-y-auto">
          <div className="mx-auto w-full max-w-[44rem] px-8 pt-8 pb-12">
            <h1 className="text-[1.25rem] font-semibold tracking-[-0.02em] text-ink">Who covered</h1>
            <div className="mt-1 max-w-[36rem] text-[0.875rem] leading-relaxed text-ink-3">
              {ledger
                ? `The last ${ledger.window_days} days. Older covers count for less, half as much every ${ledger.half_life_days} days, so one busy week doesn’t follow anyone around.`
                : error ? "" : <Skeleton className="h-10 w-full max-w-[32rem]" />}
            </div>

            {resting.length > 0 && (
              <p className="mt-6 flex items-start gap-2.5 rounded-xl border border-line bg-pane px-4 py-3 text-[0.875rem] text-ink-2">
                <HeartHandshake className="mt-0.5 size-4 shrink-0 text-ink-3" strokeWidth={1.75} />
                <span>
                  {resting.map((p) => p.name).join(" and ")} {resting.length === 1 ? "isn’t" : "aren’t"} asked first
                  next time. A plan that leans on {resting.map((p) => p.name).join(" or ")} again is turned down for
                  fairness.
                </span>
              </p>
            )}

            {!ledger && !error && (
              <div role="status" aria-busy="true" aria-label="Loading the family's covers" className="mt-6 flex flex-col gap-3">
                {[0, 1, 2, 3].map((row) => <Skeleton key={row} className="h-11 rounded-xl" />)}
              </div>
            )}
            {error && <p role="alert" className="mt-6 text-[0.875rem] text-ink-2">{error}</p>}
            {ledger && <Loads people={ledger.people} />}

            {ledger && ledger.history.length > 0 && (
              <>
                <h2 className="mt-10 text-[0.9375rem] font-semibold tracking-[-0.01em] text-ink">Every cover</h2>
                <History covers={ledger.history} />
              </>
            )}

            <a
              href="/app/explore?preset=ledger.cypher"
              className="mt-8 inline-flex items-center gap-2 text-[0.8125rem] text-ink-3 hover:text-ink"
            >
              See the query and the graph behind this
              <ArrowRight className="size-3.5" strokeWidth={2} />
            </a>
          </div>
    </LaptopShell>
  );
}
