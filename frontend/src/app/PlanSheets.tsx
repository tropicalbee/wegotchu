import { useState, type ReactNode } from "react";
import { ChevronRight, X } from "lucide-react";
import { Button } from "@/components/ui/button";
import { Sheet } from "./Sheet";
import { FamilyTime } from "./familyTime";
import type { CardFace } from "./planFace";
import type { Card } from "./threadModel";

export const OUTLINE = "h-control rounded-full border-line-strong bg-transparent text-body text-ink hover:bg-raised";
const FILLED = "h-control rounded-full text-body";
const FOCUS = "outline-none focus-visible:ring-2 focus-visible:ring-ink/70 disabled:opacity-50";

export function SheetTop({ title, onClose }: { title: string; onClose: () => void }) {
  return <>
    <span aria-hidden className="mx-auto block h-1 w-9 rounded-full bg-line-strong" />
    <header className="mt-3 flex items-center">
      <h2 className="text-title font-semibold tracking-[-0.01em] text-ink">{title}</h2>
      <button type="button" aria-label="Close" onClick={onClose} className={`-mr-2.5 ml-auto grid size-11 place-items-center rounded-full text-ink-3 hover:bg-raised hover:text-ink ${FOCUS}`}><X aria-hidden className="size-[1.125rem]" strokeWidth={2} /></button>
    </header>
  </>;
}

/** One grouped list, as the app's Settings and calendar pages group rows. */
function Group({ label, children }: { label?: ReactNode; children: ReactNode }) {
  return <section className="mt-4">
    {label && <h3 className="mb-1.5 px-1 text-caption text-ink-3">{label}</h3>}
    <ul className="divide-y divide-line overflow-hidden rounded-2xl border border-line bg-paper/40">{children}</ul>
  </section>;
}
function Row({ left, right, sub }: { left: ReactNode; right?: ReactNode; sub?: string }) {
  return <li className="flex min-h-12 items-baseline gap-3 px-4 py-3 text-body">
    <span className="min-w-0 text-ink">{left}{sub && <span className="block text-caption text-ink-2">{sub}</span>}</span>
    {right && <span className="ml-auto shrink-0 text-right text-body text-ink-3">{right}</span>}
  </li>;
}
function TapRow({ label, value, onClick, disabled }: { label: string; value?: string; onClick: () => void; disabled?: boolean }) {
  return <li>
    <button type="button" onClick={onClick} disabled={disabled} className={`flex min-h-12 w-full items-center gap-3 px-4 py-3 text-left text-body hover:bg-raised/60 active:bg-raised ${FOCUS}`}>
      <span className="text-ink">{label}</span>
      {value && <span className="ml-auto text-body text-ink-3">{value}</span>}
      <ChevronRight aria-hidden className={`size-4 shrink-0 text-ink-3 ${value ? "" : "ml-auto"}`} strokeWidth={2} />
    </button>
  </li>;
}

/** The Approve and Decline pair, on the card and at the foot of Details. */
export function Pair({ busy, approve, decline }: { busy?: boolean; approve: () => void; decline: () => void }) {
  return <div className="grid grid-cols-2 gap-3">
    <Button disabled={busy} onClick={approve} className={`${FILLED} active:opacity-85`}>{busy ? "Saving..." : "Approve"}</Button>
    <Button disabled={busy} onClick={decline} variant="outline" className={OUTLINE}>Decline</Button>
  </div>;
}

const answerOf = (decision: string | null) => decision === "approve" ? "Yes" : decision === "decline" ? "No" : "Not yet";

type DetailsProps = {
  card: Card; viewerId: string; face: CardFace; busy: boolean; downloading: boolean; onClose: () => void;
  approve: () => void; decline: () => void; cancel: () => void; answerFor: (person: { person_id: string; name: string }) => void;
  download: () => unknown; goTo?: (planId: string) => void; timezone?: string | null;
};
export function DetailsSheet({ card, viewerId, face, busy, downloading, onClose, approve, decline, cancel, answerFor, download, goTo, timezone }: DetailsProps) {
  const by = card.closes_text;
  const waitingOn = new Map(card.decide_for.map((person) => [person.person_id, person]));
  return <Sheet title={face.title} onClose={onClose}>
    <SheetTop title={face.title} onClose={onClose} />
    <FamilyTime zone={timezone} />
    {card.steps.length > 0 && <Group label="What happens">
      {card.steps.map((step, index) => <Row key={`${step.time}:${index}`} left={<><span className="num mr-3 text-ink-3">{step.time}</span>{step.text}</>} />)}
    </Group>}
    {card.approvals.length > 0 && <Group label={by && !face.ended && face.face !== "applied" ? <>Answers, by <span className="num">{by}</span></> : "Answers"}>
      {card.approvals.map((approval) => {
        const proxy = approval.decision === null ? waitingOn.get(approval.person_id) : undefined;
        if (proxy) return <TapRow key={approval.person_id} label={approval.name} value={`Answer for ${approval.name}`} onClick={() => answerFor(proxy)} />;
        const sub = approval.reason ? `“${approval.reason}”` : approval.decided_by === viewerId ? `You answered for ${approval.name}` : approval.note ?? undefined;
        return <Row key={approval.person_id} left={approval.person_id === viewerId ? "You" : approval.name} right={answerOf(approval.decision)} sub={sub} />;
      })}
    </Group>}
    <p className="mt-3 px-1 text-caption text-ink-3 [text-wrap:pretty]">
      {card.checked ? "No clashes with anyone’s calendar." : "This plan still has clashes."}
      {card.fairness && ` Fair to you: you’ve taken ${card.fairness.covered} of the last ${card.fairness.of} fixes.`}
    </p>
    {(card.superseded_by && goTo || card.applied) && <Group>
      {card.superseded_by && goTo && <TapRow label="See the plan that was used" onClick={() => { onClose(); goTo(card.superseded_by!); }} />}
      {card.applied && <TapRow label="Download .ics" disabled={downloading} onClick={() => void download()} />}
    </Group>}
    {card.can_cancel && <Group><TapRow label="Cancel this plan" onClick={cancel} /></Group>}
    {face.face === "open" && <div className="mt-5"><Pair busy={busy} approve={approve} decline={decline} /></div>}
  </Sheet>;
}

export function DeclineSheet({ noReason, onClose, send }: { noReason?: boolean; onClose: () => void; send: (reason: string | undefined) => void }) {
  const [text, setText] = useState("");
  return <Sheet title="Decline this plan?" onClose={onClose}>
    <SheetTop title="Decline this plan?" onClose={onClose} />
    <label htmlFor="decline-reason" className="mt-3 block text-caption text-ink-2">{noReason ? "No reason needed." : "Reason, if you want to give one"}</label>
    <textarea id="decline-reason" rows={3} maxLength={200} value={text} onChange={(event) => setText(event.target.value)} className="mt-1.5 w-full resize-none rounded-2xl border border-line-strong bg-paper px-4 py-3 text-field text-ink outline-none focus-visible:ring-2 focus-visible:ring-ink/70" />
    <p className="mt-2 px-1 text-caption text-ink-3">Everyone in the family can read this. wegotchu then looks for another fix.</p>
    <div className="mt-5 grid grid-cols-2 gap-3">
      <Button variant="outline" onClick={onClose} className={OUTLINE}>Keep the plan</Button>
      <Button onClick={() => send(text.trim() || undefined)} className={FILLED}>Decline</Button>
    </div>
  </Sheet>;
}

export function AnswerForSheet({ name, onClose, yes, no }: { name: string; onClose: () => void; yes: () => void; no: () => void }) {
  return <Sheet title={`Answer for ${name}`} onClose={onClose}>
    <SheetTop title={`Answer for ${name}`} onClose={onClose} />
    <p className="mt-2 text-body text-ink-2 [text-wrap:pretty]">{name} hasn’t joined yet. The family will see that you answered for them.</p>
    <div className="mt-5 grid grid-cols-2 gap-3">
      <Button onClick={yes} className={FILLED}>Yes for {name}</Button>
      <Button variant="outline" onClick={no} className={OUTLINE}>No for {name}</Button>
    </div>
  </Sheet>;
}

export function CancelSheet({ onClose, confirm }: { onClose: () => void; confirm: () => void }) {
  return <Sheet title="Cancel this plan?" onClose={onClose}>
    <SheetTop title="Cancel this plan?" onClose={onClose} />
    <p className="mt-2 text-body text-ink-2 [text-wrap:pretty]">No one’s calendar changes, and the family is told.</p>
    <div className="mt-5 grid grid-cols-2 gap-3">
      <Button variant="outline" onClick={onClose} className={OUTLINE}>Keep the plan</Button>
      <Button onClick={confirm} className={FILLED}>Cancel it</Button>
    </div>
  </Sheet>;
}
