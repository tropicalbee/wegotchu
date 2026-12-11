import { useLayoutEffect, useRef, useState } from "react";
import { ChevronDown } from "lucide-react";
import type { Api } from "./api";
import { Composer, chipsFor } from "./Composer";
import { HowWeGotHere } from "./HowWeGotHere";
import { PlanCard } from "./PlanCard";
import { AppFace, Bubble, Bubbles, Face } from "./ThreadBubbles";
import { EmptyThread, ErrorState, OfflineBanner, Skeleton, TypingBubble } from "./ThreadStates";
import { useThread } from "./useThread";

function Answer({ text, cypher }: { text: string; cypher?: string }) {
  const [open, setOpen] = useState(false);
  return <><Bubble>{text}</Bubble>{cypher && <div className="max-w-[17rem] text-[0.8125rem] text-ink-3"><button type="button" aria-expanded={open} onClick={() => setOpen((value) => !value)} className="h-9 px-3 underline">{open ? "Hide query" : "Show query"}</button>{open && <pre className="overflow-x-auto whitespace-pre-wrap rounded-xl border border-line p-3">{cypher}</pre>}</div>}</>;
}

export function Thread({ client }: { client?: Api }) {
  const thread = useThread(client);
  const { state, member } = thread;
  const scroller = useRef<HTMLElement>(null);
  const previousScroll = useRef({ height: 0, first: "" });
  useLayoutEffect(() => {
    const element = scroller.current;
    if (!element) return;
    const first = state.items[0];
    const key = first ? first.kind === "run" ? first.run_id : first.id : "";
    if (previousScroll.current.first && key !== previousScroll.current.first) {
      element.scrollTop += element.scrollHeight - previousScroll.current.height;
    } else if (!previousScroll.current.height || element.scrollHeight - element.scrollTop - element.clientHeight < 200) {
      element.scrollTop = element.scrollHeight;
    }
    previousScroll.current = { height: element.scrollHeight, first: key };
  }, [state.items, state.local.length]);
  const names = [...new Set([member?.name, ...state.items.map((item) => item.kind === "message" ? item.name : item.reporter_name)].filter((name): name is string => Boolean(name)))];
  const timeline = [...state.items.map((item) => ({ kind: "remote" as const, ts: item.ts, item })), ...state.local.filter((item) => item.kind === "question").map((item) => ({ kind: "local" as const, ts: item.ts, item }))].sort((a, b) => Date.parse(a.ts) - Date.parse(b.ts));
  return <div className="mx-auto flex h-dvh max-w-[30rem] flex-col bg-paper sm:border-x sm:border-line">
    <header className="flex shrink-0 items-center gap-3 border-b border-line px-4 pt-[max(0.625rem,env(safe-area-inset-top))] pb-2.5">
      <span aria-hidden className="relative size-10 shrink-0"><Face name={names[0] ?? "Family"} className="absolute top-0 left-0 size-[1.625rem]" /><Face name={names[1] ?? names[0] ?? "Family"} className="absolute right-0 bottom-0 size-[1.625rem] ring-2 ring-paper" /></span>
      <div className="min-w-0 leading-tight"><h1 className="text-[0.9375rem] font-semibold tracking-[-0.01em] text-ink">Our family</h1><p className="truncate text-[0.75rem] text-ink-3">{names.join(", ")}</p></div>
      <a href="/app/family" aria-label="Our family" className="ml-auto"><ChevronDown aria-hidden className="size-4 -rotate-90 text-ink-3" strokeWidth={2} /></a>
    </header>
    {state.offline && <OfflineBanner />}
    <main ref={scroller} role="log" aria-live="polite" aria-label="Family thread" className="min-h-0 flex-1 overflow-y-auto px-3 [scrollbar-width:none] [&::-webkit-scrollbar]:hidden">
      <ol className="flex min-h-full flex-col justify-end gap-6 pt-6 pb-8">
        {state.status === "loading" ? <Skeleton /> : state.status === "error" ? <ErrorState message={thread.error} retry={thread.retry} /> : timeline.length === 0 ? <EmptyThread /> : null}
        {state.nextBefore && <li className="text-center"><button type="button" disabled={thread.pending.older} onClick={() => void thread.loadOlder()} className="h-9 text-[0.8125rem] text-ink-3">{thread.pending.older ? "Loading..." : "Earlier messages"}</button></li>}
        {timeline.map((entry) => {
          if (entry.kind === "local") return <Bubbles key={entry.item.id} mine><Bubble mine>{entry.item.text}</Bubble>{state.local.filter((reply) => reply.replyTo === entry.item.id).map((reply) => <Answer key={reply.id} text={reply.text} cypher={reply.cypher} />)}</Bubbles>;
          const item = entry.item;
          if (item.kind === "message") return <Bubbles key={item.id} mine={item.person_id === member?.person_id} from={item.person_id === member?.person_id ? undefined : item.name} face={<Face name={item.name} className="size-7" />}><Bubble mine={item.person_id === member?.person_id}>{item.text}</Bubble></Bubbles>;
          return <RunBubbles key={item.run_id} item={item} thread={thread} />;
        })}
        {thread.error && state.status !== "error" && <ErrorState message={thread.error} retry={thread.retry} />}
      </ol>
    </main>
    <Composer chips={chipsFor(thread.people, member?.person_id)} send={thread.send} pending={Boolean(thread.pending.send)} offline={state.offline} />
  </div>;
}

function RunBubbles({ item, thread }: { item: Extract<ReturnType<typeof useThread>["state"]["items"][number], { kind: "run" }>; thread: ReturnType<typeof useThread> }) {
  const mine = item.reporter_id === thread.member?.person_id;
  return <>
    <Bubbles mine={mine} from={mine ? undefined : item.reporter_name} face={<Face name={item.reporter_name} className="size-7" />}><Bubble mine={mine}>{item.text}</Bubble></Bubbles>
    <Bubbles from="wegotchu" face={<AppFace />}>
      {item.status === "running" ? <TypingBubble /> : <Bubble>{item.summary ?? "We couldn’t find a fix that works for everyone yet."}</Bubble>}
      {item.status !== "running" && <div className="w-[18.5rem]">
        {item.plan_ids.map((id) => thread.state.cards[id] ? <PlanCard key={id} card={thread.state.cards[id]} pending={thread.pending[id] || thread.pending.download} approve={thread.approve} decline={thread.decline} apply={thread.apply} download={thread.download} /> : null)}
        {item.plan_ids.length === 0 && <p className="mt-2 text-[0.875rem] text-ink-3">Ask someone directly, or change the plan by hand.</p>}
        <HowWeGotHere runId={item.run_id} steps={thread.state.steps[item.run_id] ?? []} hidden={thread.state.hidden} pending={thread.pending} thatsRight={thread.thatsRight} overrule={thread.overrule} />
      </div>}
    </Bubbles>
  </>;
}
