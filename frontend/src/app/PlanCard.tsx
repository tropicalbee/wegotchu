import { Check, HeartHandshake, ShieldCheck } from "lucide-react";
import { Button } from "@/components/ui/button";
import type { Card } from "./threadModel";

type Props = { card: Card; pending?: boolean; approve: (id: string) => unknown; decline: (id: string) => unknown; apply: (id: string) => unknown; download: () => unknown };
export function PlanCard({ card, pending, approve, decline, apply, download }: Props) {
  return <article className="mt-1 rounded-2xl border border-line-strong bg-pane p-4">
    <h2 className="text-[1rem] leading-snug font-semibold tracking-[-0.01em] text-ink">{card.title}</h2>
    <p className="mt-1 text-[0.875rem] text-ink-2">{card.summary}</p>
    {card.steps.length > 0 && <ol className="mt-4 ml-1 border-l border-line-strong pl-4">{card.steps.map((step, index) => <li key={`${step.time}:${index}`} className="relative flex items-baseline gap-3 pb-2.5 last:pb-0"><span className="absolute top-[0.45rem] -left-[1.2rem] size-[0.4375rem] rounded-full border border-ink-3 bg-pane" /><span className="num w-10 shrink-0 text-[0.8125rem] text-ink-3">{step.time}</span><span className="text-[0.9375rem] text-ink">{step.text}</span></li>)}</ol>}
    <div className="mt-4 flex flex-col gap-1 text-[0.75rem] text-ink-3">
      <p className="flex items-center gap-1.5"><ShieldCheck className="size-3.5 shrink-0" strokeWidth={1.75} />{card.checked ? "Checked: no clashes" : "This plan still has clashes"}</p>
      {card.fairness && <p className="flex items-center gap-1.5"><HeartHandshake className="size-3.5 shrink-0" strokeWidth={1.75} />Fair: you covered {card.fairness.covered} of the last {card.fairness.of}</p>}
      {card.approvals.filter((approval) => approval.decision).map((approval) => <p key={approval.person_id} className="flex items-center gap-1.5 text-fix-ink"><Check className="size-3.5 shrink-0" strokeWidth={2.5} />{approval.name} {approval.decision === "approve" ? "approved" : "declined"}</p>)}
    </div>
    {(card.fairness !== null || card.my_decision || card.can_approve) && (card.applied || card.ready_to_apply || card.my_decision || card.can_approve) && <footer className="mt-4 flex items-center gap-2 border-t border-line pt-4">
      {card.applied ? <div className="text-[0.875rem] text-fix-ink"><p className="flex items-center gap-1.5"><Check className="size-3.5" />Calendars updated</p><button type="button" onClick={() => void download()} disabled={pending} className="mt-2 underline">Download .ics</button></div>
        : card.ready_to_apply ? <Button disabled={pending} onClick={() => void apply(card.plan_id)} className="h-10 rounded-full px-6 text-[0.875rem] active:opacity-85">{pending ? "Updating..." : "Update calendars"}</Button>
        : card.my_decision === "approve" ? <p className="rounded-full bg-fix-soft px-3 py-2 text-[0.8125rem] text-fix-ink">You approved · waiting for others</p>
        : card.my_decision === "decline" ? <p className="text-[0.875rem] text-ink-3">You declined this plan</p>
        : card.can_approve ? <><Button disabled={pending} onClick={() => void approve(card.plan_id)} className="h-10 rounded-full px-6 text-[0.875rem] active:opacity-85">{pending ? "Saving..." : "Approve"}</Button><Button disabled={pending} onClick={() => void decline(card.plan_id)} variant="ghost" className="h-10 rounded-full px-4 text-[0.875rem] text-ink-2 active:bg-raised">Decline</Button></> : null}
    </footer>}
  </article>;
}
