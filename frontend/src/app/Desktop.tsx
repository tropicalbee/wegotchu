import { useEffect, useState } from "react";
import api, { type Api } from "./api";
import { Composer, chipsFor, type Draft } from "./Composer";
import { ForYouSheet, scrollToPlan } from "./ForYouSheet";
import { GraphPane } from "./GraphPane";
import { Face, LaptopShell, Sidebar } from "./LaptopShell";
import type { GraphData, RunDetail } from "./runModel";
import { ThreadLog } from "./Thread";
import { useThread } from "./useThread";

export { Face, Sidebar };

/**
 * The household graph and one run's detail, refetched whenever `version` changes (the thread bumps it on every
 * run or plan update it hears about). `runId` null shows the graph alone.
 */
export function useRunPane(client: Api, runId: string | null, version: string) {
  const [graph, setGraph] = useState<GraphData | null>(null);
  const [detail, setDetail] = useState<RunDetail | null>(null);
  const [error, setError] = useState("");
  useEffect(() => {
    let active = true;
    Promise.all([
      client.get<GraphData>("/household/graph"),
      runId ? client.get<RunDetail>(`/runs/${encodeURIComponent(runId)}`) : Promise.resolve(null),
    ]).then(
      ([nextGraph, nextDetail]) => { if (active) { setGraph(nextGraph); setDetail(nextDetail); setError(""); } },
      () => { if (active) setError("Can’t load the household graph."); },
    );
    return () => { active = false; };
  }, [client, runId, version]);
  return { graph, detail, error };
}

/** A short key that changes whenever a run starts, finishes, or one of its plans moves on. */
export function threadVersion(thread: ReturnType<typeof useThread>) {
  const runs = thread.state.items.filter((item) => item.kind === "run");
  const cards = Object.values(thread.state.cards).map((card) => `${card.plan_id}:${card.applied}:${card.approvals.map((a) => a.decision ?? "-").join("")}`);
  return [...runs.map((run) => `${run.run_id}:${run.status}`), ...cards].join("|");
}

export function latestRunId(thread: ReturnType<typeof useThread>): string | null {
  const runs = thread.state.items.filter((item) => item.kind === "run");
  return runs.length ? runs[runs.length - 1].run_id : null;
}

/** Laptop and tablet: people on the left, the family thread in the middle, the live graph and its plans on the right. */
export function Desktop({ client = api }: { client?: Api }) {
  const thread = useThread(client);
  const runId = latestRunId(thread);
  const pane = useRunPane(client, runId, threadVersion(thread));
  const provider = pane.detail?.provider;
  const [forYouOpen, setForYouOpen] = useState(false);
  const [draft, setDraft] = useState<Draft | null>(null);
  return (
    <LaptopShell
      active="Family thread"
      client={client}
      forYou={{ count: thread.forYou.count, open: forYouOpen, onOpen: () => setForYouOpen((open) => !open) }}
      mainClassName="flex min-w-0 flex-col"
      badge={provider ? <span className="rounded-md border border-line px-2 py-0.5 font-mono text-[0.75rem] text-ink-3">{provider}</span> : null}
      aside={<GraphPane graph={pane.graph} detail={pane.detail} />}
    >
      {thread.state.offline && (
        <p role="status" className="border-b border-line px-8 py-2 text-[0.8125rem] text-ink-3">You’re offline. Your messages will wait.</p>
      )}
      <ThreadLog thread={thread} wide />
      <div className="mx-auto w-full max-w-[42rem] px-5 pb-3">
        <Composer chips={chipsFor(thread.people, thread.member?.person_id)} send={thread.send} pending={Boolean(thread.pending.send)} offline={thread.state.offline} draft={draft} />
      </div>
      {forYouOpen && <ForYouSheet
        forYou={thread.forYou}
        status={thread.forYouStatus}
        retry={thread.retry}
        placement="panel"
        onClose={() => setForYouOpen(false)}
        onOpenPlan={(planId) => { setForYouOpen(false); requestAnimationFrame(() => scrollToPlan(planId)); }}
        onThank={(text) => { setForYouOpen(false); setDraft({ id: Date.now(), text }); }}
      />}
    </LaptopShell>
  );
}
