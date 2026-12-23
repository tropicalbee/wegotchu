import { Fragment, useEffect, useLayoutEffect, useRef, useState } from "react";
import { nothingToAsk, type LocalItem } from "./threadModel";
import { ChevronDown, Settings } from "lucide-react";
import api, { type Api } from "./api";
import { Composer, chipsFor } from "./Composer";
import { ForYouBell } from "./ForYouBell";
import { scrollToPlan } from "./ForYouSheet";
import { HowWeGotHere } from "./HowWeGotHere";
import { prefetch } from "./screenCache";
import { PlanCard } from "./PlanCard";
import { PlanNotes } from "./PlanNotes";
import { useThreadIntent } from "./threadIntent";
import { AppFace, Bubble, Bubbles, Face, Wide } from "./ThreadBubbles";
import { EmptyThread, ErrorState, OfflineBanner, Skeleton, TypingBubble } from "./ThreadStates";
import { useThread } from "./useThread";

function Answer({ text, cypher }: { text: string; cypher?: string }) {
  const [open, setOpen] = useState(false);
  return <><Bubble>{text}</Bubble>{cypher && <div className="max-w-[17rem] text-caption text-ink-3"><button type="button" aria-expanded={open} onClick={() => setOpen((value) => !value)} className="h-9 px-3 underline">{open ? "Hide query" : "Show query"}</button>{open && <pre className="overflow-x-auto whitespace-pre-wrap rounded-xl border border-line p-3">{cypher}</pre>}</div>}</>;
}

function Offer({ find, no }: { find: () => unknown; no: () => void }) {
  const button = "relative h-control-sm rounded-full border border-line-strong px-3.5 text-caption text-ink-2 hover:bg-raised hover:text-ink active:bg-raised after:absolute after:-inset-y-1.5 after:inset-x-0 after:content-['']";
  // The buttons go away with the question, so focus moves to the message box first.
  const toBox = () => document.getElementById("say")?.focus();
  return <div role="group" aria-label="Did a plan change?" className="flex flex-wrap items-center justify-end gap-2 py-1">
    <span className="text-caption text-ink-3">Did a plan change?</span>
    <button type="button" onClick={() => { toBox(); void find(); }} className={button}>Find a fix</button>
    <button type="button" onClick={() => { toBox(); no(); }} className={button}>No</button>
  </div>;
}

type ThreadApi = ReturnType<typeof useThread>;

function Choices({ item, choose }: { item: LocalItem; choose: ThreadApi["choose"] }) {
  if (!item.choices?.length) return null;
  return <div role="group" aria-label="Which plan?" className="flex flex-wrap gap-2 py-1">
    {item.choices.map((choice) => <button key={`${choice.id}:${choice.change ?? ""}`} type="button" onClick={() => { document.getElementById("say")?.focus(); void choose(item, choice.id, choice.change); }} className="h-control-sm rounded-full border border-line-strong px-3.5 text-caption text-ink-2 hover:bg-raised hover:text-ink">{choice.when ? `${choice.title}, ${choice.when}` : choice.title}</button>)}
  </div>;
}

/** The conversation itself. The phone keeps it pinned to the newest message; the laptop opens at the top. */
export function ThreadLog({ thread, wide = false }: { thread: ThreadApi; wide?: boolean }) {
  const { state, member } = thread;
  const scroller = useRef<HTMLElement>(null);
  const previousScroll = useRef({ height: 0, first: "" });
  // Whether the phone follows the newest message; only the person scrolling up turns it off.
  const stick = useRef(true);
  const lastTop = useRef(0);
  // Set while the log rests on a plan someone asked for, so nothing pulls it away until they move.
  const held = useRef(false);
  // An object, so asking for the same plan again scrolls again.
  const [target, setTarget] = useState<{ plan: string } | null>(null);
  const found = useRef(false);
  // Once the card has been shown, moving the log ends the request: later cards must not pull them back.
  const release = () => { held.current = false; if (found.current) setTarget(null); };
  useThreadIntent("plan", (plan) => { found.current = false; setTarget({ plan }); });
  // Sending lets go of the plan and follows the newest message again.
  useLayoutEffect(() => {
    if (!thread.pending.send) return;
    held.current = false;
    stick.current = true;
    setTarget(null);
    const element = scroller.current;
    if (element) element.scrollTop = element.scrollHeight;
  }, [thread.pending.send]);
  const onScroll = () => {
    const element = scroller.current!;
    if (element.scrollHeight - element.scrollTop - element.clientHeight <= 200) { if (!held.current) stick.current = true; }
    else if (element.scrollTop < lastTop.current) stick.current = false;
    lastTop.current = element.scrollTop;
  };
  // Opening something must not scroll the tapped button away.
  const onOpen = (event: React.MouseEvent) => { if ((event.target as Element).closest("[aria-expanded]")) stick.current = false; };
  // Plan cards load after the first scroll, so follow the content as it grows.
  useEffect(() => {
    const element = scroller.current;
    if (wide || !element || typeof ResizeObserver === "undefined") return;
    const observer = new ResizeObserver(() => { if (stick.current) element.scrollTop = element.scrollHeight; });
    observer.observe(element);
    if (element.firstElementChild) observer.observe(element.firstElementChild);
    return () => observer.disconnect();
  }, [wide]);
  useLayoutEffect(() => {
    const element = scroller.current;
    if (!element) return;
    const first = state.items[0];
    const key = first ? first.kind === "run" ? first.run_id : first.id : "";
    if (previousScroll.current.first && key !== previousScroll.current.first) {
      element.scrollTop += element.scrollHeight - previousScroll.current.height;
    } else if ((!previousScroll.current.height && !wide) || (!held.current && element.scrollHeight - element.scrollTop - element.clientHeight < 200)) {
      element.scrollTop = element.scrollHeight;
    }
    previousScroll.current = { height: element.scrollHeight, first: key };
  }, [state.items, state.local.length, wide]);
  // The card may load after the request; scroll again as others arrive, and give up once loading is done.
  useEffect(() => {
    if (!target) return;
    if (document.getElementById(`plan-${target.plan}`)) {
      found.current = true;
      stick.current = false;
      held.current = true;
      scrollToPlan(target.plan);
    }
    if (thread.settled) setTarget(null);
  }, [target, thread.settled, state.cards]);
  const timeline = [...state.items.map((item) => ({ kind: "remote" as const, ts: item.ts, item })), ...state.local.filter((item) => item.kind === "question" || !item.replyTo).map((item) => ({ kind: "local" as const, ts: item.ts, item }))].sort((a, b) => Date.parse(a.ts) - Date.parse(b.ts));
  // Inside the laptop window the page already has its <main>, so the log is a section there.
  const Log = wide ? "section" : "main";
  return <Wide.Provider value={wide}>
    <Log ref={scroller} onScroll={onScroll} onClickCapture={onOpen} onWheelCapture={release} onTouchStartCapture={release} onPointerDownCapture={release} onKeyDownCapture={release} role="log" aria-live="polite" aria-label="Family thread" className={wide ? "min-h-0 flex-1 overflow-y-auto [scrollbar-width:none] [mask-image:linear-gradient(to_bottom,#000_calc(100%-2.5rem),transparent)]" : "min-h-0 flex-1 overflow-y-auto px-3 [scrollbar-width:none] [&::-webkit-scrollbar]:hidden"}>
      <ol className={wide ? "mx-auto flex w-full max-w-[42rem] flex-col gap-6 px-8 pt-8 pb-10" : "flex min-h-full flex-col justify-end gap-6 pt-6 pb-8"}>
        {state.status === "loading" ? <Skeleton /> : state.status === "error" ? <ErrorState message={thread.error} retry={thread.retry} /> : timeline.length === 0 && !thread.waiting ? <EmptyThread /> : null}
        {state.nextBefore && <li className="text-center"><button type="button" disabled={thread.pending.older} onClick={() => void thread.loadOlder()} className="h-9 text-caption text-ink-3">{thread.pending.older ? "Loading..." : "Earlier messages"}</button></li>}
        {timeline.map((entry) => {
          if (entry.kind === "local" && entry.item.kind !== "question") return <Bubbles key={entry.item.id} from="wegotchu" face={<AppFace />}><Answer text={entry.item.text} cypher={entry.item.cypher} /><Choices item={entry.item} choose={thread.choose} /></Bubbles>;
          if (entry.kind === "local") return <Bubbles key={entry.item.id} mine><Bubble mine>{entry.item.text}</Bubble>{state.local.filter((reply) => reply.replyTo === entry.item.id).map((reply) => <Fragment key={reply.id}><Answer text={reply.text} cypher={reply.cypher} /><Choices item={reply} choose={thread.choose} /></Fragment>)}</Bubbles>;
          const item = entry.item;
          if (item.kind === "message") return <Bubbles key={item.id} mine={item.person_id === member?.person_id} from={item.person_id === member?.person_id ? undefined : item.name} face={<Face name={item.name} className="size-7" />}><Bubble mine={item.person_id === member?.person_id}>{item.text}</Bubble>{thread.offer?.messageId === item.id && <Offer find={thread.findFix} no={thread.dismissOffer} />}</Bubbles>;
          return <RunBubbles key={item.run_id} item={item} thread={thread} wide={wide} />;
        })}
        {/* Hidden from a screen reader: the live log reads the real message once it lands. */}
        {thread.waiting?.text && <Bubbles mine><div aria-hidden className="opacity-50"><Bubble mine>{thread.waiting.text}</Bubble></div></Bubbles>}
        {thread.waiting?.typing && <Bubbles from="wegotchu" face={<AppFace />}><TypingBubble client={thread.client} /></Bubbles>}
        {thread.error && state.status !== "error" && <ErrorState message={thread.error} retry={thread.conflict ? undefined : thread.retry} />}
      </ol>
    </Log>
  </Wide.Provider>;
}

export function Thread({ client }: { client?: Api }) {
  const thread = useThread(client);
  const { state, member } = thread;
  const warm = (key: string) => ({ onPointerEnter: () => prefetch(client ?? api, [key]), onFocus: () => prefetch(client ?? api, [key]) });
  const names = [...new Set([member?.name, ...state.items.map((item) => item.kind === "message" ? item.name : item.reporter_name)].filter((name): name is string => Boolean(name)))];
  return <div className="mx-auto flex h-dvh max-w-[30rem] flex-col bg-paper sm:border-x sm:border-line">
    <header className="flex shrink-0 items-center gap-3 border-b border-line px-4 pt-[max(0.625rem,env(safe-area-inset-top))] pb-2.5">
      <span aria-hidden className="relative size-10 shrink-0"><Face name={names[0] ?? "Family"} className="absolute top-0 left-0 size-[1.625rem]" /><Face name={names[1] ?? names[0] ?? "Family"} className="absolute right-0 bottom-0 size-[1.625rem] ring-2 ring-paper" /></span>
      <div className="min-w-0 leading-tight"><h1 className="text-body font-semibold tracking-[-0.01em] text-ink">Our family</h1><p className="truncate text-caption text-ink-3">{names.join(", ")}</p></div>
      <span className="ml-auto flex items-center gap-1">
        <ForYouBell client={client} />
        <a href="/app/settings" aria-label="Settings" {...warm("settings")} className="grid size-9 place-items-center rounded-full text-ink-3 hover:bg-raised hover:text-ink"><Settings aria-hidden className="size-4" strokeWidth={1.75} /></a>
        {member?.admin && <a href="/app/family" aria-label="Our family" {...warm("family")} className="grid size-9 place-items-center rounded-full hover:bg-raised"><ChevronDown aria-hidden className="size-4 -rotate-90 text-ink-3" strokeWidth={2} /></a>}
      </span>
    </header>
    {state.offline && <OfflineBanner />}
    <ThreadLog thread={thread} />
    <Composer chips={chipsFor(thread.people, member?.person_id)} send={thread.send} pending={Boolean(thread.pending.send)} offline={state.offline} />
  </div>;
}

function RunBubbles({ item, thread, wide }: { item: Extract<ThreadApi["state"]["items"][number], { kind: "run" }>; thread: ThreadApi; wide: boolean }) {
  const mine = item.reporter_id === thread.member?.person_id;
  const reply = item.status === "running" ? <TypingBubble client={thread.client} runId={item.run_id} /> : <Bubble>{item.summary ?? "We couldn’t find a fix that works for everyone yet."}</Bubble>;
  const result = item.status !== "running" && <>
    {item.plan_ids.map((id) => thread.state.cards[id] ? <Fragment key={id}><PlanCard timezone={thread.member?.timezone} card={thread.state.cards[id]} viewerId={thread.member?.person_id ?? ""} wide={wide} pending={thread.pending[id]} downloading={thread.pending.download} failed={thread.failed[id]} approve={thread.approve} decline={thread.decline} apply={thread.apply} cancel={thread.cancel} download={thread.download} goTo={scrollToPlan} /><PlanNotes client={thread.client} leftOut={thread.leftOut === id} nudge={thread.nudge === id} /></Fragment> : null)}
    {item.plan_ids.length === 0 && !nothingToAsk(item) && <p className="mt-2 text-body text-ink-3">Ask someone directly, or change the plan by hand.</p>}
    <HowWeGotHere runId={item.run_id} wide={wide} steps={thread.state.steps[item.run_id] ?? []} hidden={thread.state.hidden} pending={thread.pending} thatsRight={thread.thatsRight} overrule={thread.overrule} />
  </>;
  // A retry is the same message tried again; hide the words only when the first try is on screen to say them.
  // A fix asked for after a message must not say it again either.
  const repeated = thread.state.items.some((other) => (other.kind === "message" ? other.person_id === item.reporter_id : Boolean(item.retry) && other.reporter_id === item.reporter_id) && other.text === item.text && Date.parse(other.ts) < Date.parse(item.ts));
  const said = repeated ? null : <Bubbles mine={mine} from={mine ? undefined : item.reporter_name} face={<Face name={item.reporter_name} className="size-7" />}><Bubble mine={mine}>{item.text}</Bubble></Bubbles>;
  // On a laptop the plan card spans the whole column, lined up with the message box.
  if (wide) return <>
    {said}
    <li id={`run-${item.run_id}`} className="flex flex-col gap-3"><Bubbles as="div" from="wegotchu" face={<AppFace />}>{reply}</Bubbles>{result}</li>
  </>;
  return <>
    {said}
    <Bubbles from="wegotchu" face={<AppFace />}>
      {reply}
      {result && <div className="w-[18.5rem]">{result}</div>}
    </Bubbles>
  </>;
}
