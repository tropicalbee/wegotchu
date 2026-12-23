import { useEffect, useRef, useState } from "react";
import { Check, ChevronRight, Loader2 } from "lucide-react";
import { Button } from "@/components/ui/button";
import { cardFace } from "./planFace";
import { AnswerForSheet, CancelSheet, DeclineSheet, DetailsSheet, OUTLINE, Pair } from "./PlanSheets";
import type { Card } from "./threadModel";

type Props = {
  card: Card; viewerId: string; wide?: boolean; pending?: boolean; downloading?: boolean; failed?: boolean;
  approve: (planId: string, personId?: string) => unknown;
  decline: (planId: string, opts?: { reason?: string; personId?: string }) => unknown;
  apply: (planId: string) => unknown;
  cancel: (planId: string) => unknown;
  download: () => unknown;
  goTo?: (planId: string) => void;
  /** The family's zone, said in Details when this device's clock differs. */
  timezone?: string | null;
};
type Sheet = null | "details" | "decline" | "answerFor" | "cancel";
type Proxy = { person_id: string; name: string };

/** The card says what you do, one line of state and the one decision of that state. The rest is in Details. */
export function PlanCard({ card, viewerId, wide, pending, downloading, failed, approve, decline, apply, cancel, download, goTo, timezone }: Props) {
  const [sheet, setSheet] = useState<Sheet>(null);
  const [proxy, setProxy] = useState<Proxy | null>(null);
  const chevron = useRef<HTMLButtonElement>(null);
  const fromDetails = useRef(false);
  // A sheet opened from Details leaves its opener behind, so focus goes back to the chevron when it closes.
  useEffect(() => {
    if (sheet === null && fromDetails.current) { fromDetails.current = false; chevron.current?.focus(); }
  }, [sheet]);
  const show = (next: Sheet) => { if (next) fromDetails.current = sheet === "details"; setSheet(next); };
  const view = cardFace(card, viewerId, { pending, failed });
  const quiet = view.tone === "quiet";
  const busy = view.busy;
  const act = (work: () => unknown) => { show(null); void work(); };
  const id = card.plan_id;
  const openAnswerFor = (person: Proxy) => { setProxy(person); show("answerFor"); };
  const { action } = view;
  return <article id={`plan-${id}`} className={`rounded-2xl border border-line bg-pane ${wide ? "p-5" : "p-4"}`}>
    <div className="flex items-start gap-2">
      <div className="min-w-0 flex-1">
        <h2 className={`text-title leading-snug font-semibold tracking-[-0.01em] ${quiet ? "text-ink-2" : "text-ink"}`}>{view.title}</h2>
        {view.note && <p className="mt-1 text-caption text-ink-3 [text-wrap:pretty]">{view.note}</p>}
        {view.summary && <p className={`mt-0.5 text-body leading-snug [text-wrap:pretty] ${quiet ? "text-ink-3" : "text-ink-2"}`}>{view.summary}</p>}
      </div>
      {view.details && <button ref={chevron} type="button" aria-label={`Details: ${view.title}`} onClick={() => show("details")} className="-mt-2.5 -mr-3 grid size-11 shrink-0 place-items-center rounded-full text-ink-3 hover:text-ink active:bg-raised outline-none focus-visible:ring-2 focus-visible:ring-ink/70 disabled:opacity-50"><ChevronRight aria-hidden className="size-[1.125rem]" strokeWidth={2} /></button>}
    </div>
    <p role={view.alert ? "alert" : "status"} className={`flex items-start gap-1.5 text-body leading-snug [text-wrap:pretty] ${view.ended ? "mt-1" : "mt-3"} ${view.tone === "done" ? "text-fix-ink" : view.ended ? "text-ink-3" : "text-ink-2"}`}>
      {view.spinner && <Loader2 aria-hidden className="mt-0.5 size-3.5 shrink-0 motion-safe:animate-spin" strokeWidth={2} />}
      {view.tone === "done" && <Check aria-hidden className="mt-0.5 size-3.5 shrink-0" strokeWidth={2.5} />}
      <span>{view.status}</span>
    </p>
    {action.kind === "decide" && <div className={wide ? "mt-4 max-w-[15rem]" : "mt-4"}><Pair busy={busy} approve={() => void approve(id)} decline={() => show("decline")} /></div>}
    {action.kind === "answerFor" && <Button variant="outline" disabled={busy} onClick={() => openAnswerFor(action)} className={`mt-4 w-full ${OUTLINE}`}>Answer for {action.name}</Button>}
    {action.kind === "update" && <Button disabled={busy} onClick={() => void apply(id)} className="mt-4 h-control w-full rounded-full text-body">{busy ? "Updating..." : "Update calendars"}</Button>}
    {action.kind === "next" && goTo && <Button onClick={() => goTo(action.plan_id)} className="mt-4 h-control w-full rounded-full text-body">See the next plan</Button>}
    {sheet === "details" && <DetailsSheet timezone={timezone} card={card} viewerId={viewerId} face={view} busy={busy} downloading={Boolean(downloading)} onClose={() => show(null)} approve={() => act(() => approve(id))} decline={() => show("decline")} cancel={() => show("cancel")} answerFor={openAnswerFor} download={download} goTo={goTo} />}
    {sheet === "decline" && <DeclineSheet noReason={card.last_resort} onClose={() => show(null)} send={(reason) => act(() => decline(id, { reason }))} />}
    {sheet === "answerFor" && proxy && <AnswerForSheet name={proxy.name} onClose={() => show(null)} yes={() => act(() => approve(id, proxy.person_id))} no={() => act(() => decline(id, { personId: proxy.person_id }))} />}
    {sheet === "cancel" && <CancelSheet onClose={() => show(null)} confirm={() => act(() => cancel(id))} />}
  </article>;
}
