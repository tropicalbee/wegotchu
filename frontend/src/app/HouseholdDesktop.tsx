import { ChevronRight, Globe, KeyRound, Link2, MapPin, PenLine, Plus, X } from "lucide-react";
import { useEffect, useRef, useState, type ReactNode } from "react";
import { Dialog } from "radix-ui";
import { Avatar, AvatarFallback } from "@/components/ui/avatar";
import { Button } from "@/components/ui/button";
import { cn } from "@/lib/utils";
import { RecoveryCode } from "./Access";
import api, { type Api } from "./api";
import { isSignedIn, LinkTrouble, ManagePerson, RemoveAsk, signedInLine, SignOutEverywhere } from "./Household";
import { ReachNote } from "./ReachNote";
import { LaptopShell, Section } from "./LaptopShell";
import { navigate } from "./navigation";
import { noTravelTimes, placeCount } from "./onboarding";
import { FieldError, OnboardingState } from "./OnboardingState";
import { AddPerson } from "./StartFamily";
import { useHousehold, type Member } from "./useHousehold";

const FOCUS = "outline-none focus-visible:ring-2 focus-visible:ring-ink/70";
const LIST = "divide-y divide-line overflow-hidden rounded-2xl border border-line bg-pane";
const SMALL = "h-control-sm shrink-0 rounded-full border-line-strong bg-transparent px-3.5 text-caption text-ink";
const rowOf = (id: string) => document.querySelector<HTMLElement>(`[data-person-row="${CSS.escape(id)}"]`);

function Face({ person, className }: { person: Member; className?: string }) {
  return (
    <Avatar className={cn("size-9 border border-line-strong", className)}>
      <AvatarFallback className={cn("text-caption font-medium", person.joined ? "bg-raised text-ink" : "bg-transparent text-ink-3")}>{person.name[0]}</AvatarFallback>
    </Avatar>
  );
}

/** One line of a list: a button as a whole when it has `onClick` and no button of its own. */
function Row({ icon: Icon, label, hint, value, action, onClick }: { icon: typeof MapPin; label: string; hint?: string; value?: string; action?: ReactNode; onClick?: () => void }) {
  const body = (
    <>
      <Icon className="size-[1.125rem] shrink-0 text-ink-2" strokeWidth={1.75} />
      <span className="min-w-0 flex-1">
        <span className="block text-body text-ink">{label}</span>
        {hint && <span className="block text-caption text-ink-3">{hint}</span>}
      </span>
      {value && <span className="num text-caption text-ink-3">{value}</span>}
      {action}
    </>
  );
  const shape = "flex min-h-14 w-full items-center gap-3 px-4 py-3 text-left";
  return (
    <li>
      {onClick ? (
        <button type="button" onClick={onClick} className={cn(shape, "hover:bg-raised/60", FOCUS)}>
          {body}
          <ChevronRight aria-hidden className="size-4 text-ink-3" strokeWidth={2} />
        </button>
      ) : <div className={shape}>{body}</div>}
    </li>
  );
}

type View = ReturnType<typeof useHousehold>;

function PersonActions({ person, view, onEdit, onRemove, onClose }: { person: Member; view: View; onEdit: () => void; onRemove: () => void; onClose: () => void }) {
  return (
    <>
      <header className="flex items-center gap-3">
        <Face person={person} className="size-11" />
        <div className="min-w-0">
          <Dialog.Title className="text-title font-semibold tracking-[-0.01em] text-ink">{person.name}</Dialog.Title>
          <p className="text-caption text-ink-3">{person.role}, {person.can_drive ? "can drive" : "can’t drive"}</p>
        </div>
        <Dialog.Close aria-label="Close" className={cn("ml-auto grid size-9 place-items-center rounded-full border border-line-strong bg-pane text-ink hover:bg-raised", FOCUS)}>
          <X aria-hidden className="size-4" strokeWidth={2.25} />
        </Dialog.Close>
      </header>
      <ul className={cn(LIST, "mt-5")}>
        <Row icon={PenLine} label="Name, role and driving" onClick={onEdit} />
        {person.has_agent && !isSignedIn(person) && (
          <Row icon={Link2} label="Send a new link" hint="For a new or lost phone. Works once." action={
            <Button variant="outline" className={SMALL} disabled={view.pending.send} onClick={() => void view.send(person, false)}>
              {view.copiedByPerson[person.id] ? "Copied" : "Copy"}
            </Button>
          } />
        )}
      </ul>
      {person.has_agent && !isSignedIn(person) && <ReachNote />}
      {person.has_agent && isSignedIn(person) && <p className="mt-3 text-caption text-ink-2">{signedInLine(person.name)}</p>}
      <LinkTrouble person={person} state={view} />
      <SignOutEverywhere person={person} state={view} onDone={onClose} />
      <ManagePerson person={person} state={view} onRemove={onRemove} />
    </>
  );
}

/** One person at the right edge, like For you: not modal, no dimming, another row switches it. */
function PersonPanel({ person, view, onEdit, onRemove, onClose }: { person: Member; view: View; onEdit: () => void; onRemove: () => void; onClose: () => void }) {
  // Switching rows keeps the dialog open, so it is told to take focus; the first opening does it by itself.
  const content = useRef<HTMLDivElement>(null);
  useEffect(() => { content.current?.querySelector("button")?.focus(); }, [person.id]);
  return (
    <Dialog.Root open modal={false} onOpenChange={(open) => { if (!open) onClose(); }}>
      <Dialog.Portal>
        <Dialog.Content
          ref={content}
          aria-describedby={undefined}
          onInteractOutside={(event) => { if ((event.target as Element).closest("[data-person-row]")) event.preventDefault(); }}
          // Focus falls to the body when it was inside; anywhere else the person has already moved on.
          onCloseAutoFocus={(event) => { event.preventDefault(); if (document.activeElement === document.body) rowOf(person.id)?.focus(); }}
          className="fixed top-12 right-0 bottom-0 z-10 flex w-[24.5rem] flex-col overflow-y-auto border-l border-line bg-paper px-5 pt-4 pb-5"
        >
          <PersonActions key={person.id} person={person} view={view} onEdit={onEdit} onRemove={onRemove} onClose={onClose} />
        </Dialog.Content>
      </Dialog.Portal>
    </Dialog.Root>
  );
}

/** Admin only, on a laptop: the family's people, places, today's AI use and the recovery code. */
export function HouseholdDesktop({ client = api }: { client?: Api }) {
  const view = useHousehold(client);
  const [openId, setOpenId] = useState<string | null>(null);
  const [editing, setEditing] = useState<Member | null>(null);
  const [adding, setAdding] = useState(false);
  const [removing, setRemoving] = useState<Member | null>(null);
  const data = view.data;
  const people = data?.people ?? [];
  const person = people.find((p) => p.id === openId);
  const usage = data?.usage;
  const toJoin = people.filter((p) => p.has_agent && !p.joined && !p.you).length;
  if (view.recovery) return <RecoveryCode code={view.recovery} onSaved={view.closeRecovery} />;
  const show = (id: string) => {
    view.clearErrors();
    setOpenId(id);
  };
  const edit = (who: Member) => {
    // The sheet gives focus back to whatever has it now, and the panel is about to go.
    rowOf(who.id)?.focus();
    view.clearErrors();
    setOpenId(null);
    setEditing(who);
  };

  return (
    <LaptopShell active="Family" client={client} mainClassName="overflow-y-auto [scrollbar-width:none]">
      <div className="mx-auto w-full max-w-[56rem] px-8 pt-8 pb-12">
        <OnboardingState status={view.status} error={view.errors.load} retry={view.retry} />
        <FieldError message={view.errors.recovery} />
        {data && (
          <>
            <div className="pb-8">
              <h1 className="text-heading font-semibold tracking-[-0.02em] text-ink">{data.household_name || "Our family"}</h1>
              <p className="text-body text-ink-3">{people.length} {people.length === 1 ? "person" : "people"}{toJoin > 0 && `, ${toJoin} still to join`}</p>
            </div>
            <Section
              title="People"
              about="Open someone to send them a link or change their details."
              action={<Button className="h-control-sm rounded-full px-3.5 text-caption" onClick={() => { view.clearErrors(); setAdding(true); }}><Plus className="size-3.5" strokeWidth={2.25} />Add someone</Button>}
            >
              <ul className={LIST}>
                {people.map((p) => (
                  <li key={p.id}>
                    <button type="button" data-person-row={p.id} disabled={p.you} onClick={() => show(p.id)} aria-pressed={openId === p.id} className={cn("flex min-h-14 w-full items-center gap-3 px-4 py-3 text-left enabled:hover:bg-raised/60", openId === p.id && "bg-raised", FOCUS)}>
                      <Face person={p} />
                      <span className="min-w-0 flex-1">
                        <span className="block text-body text-ink">{p.name}</span>
                        <span className="block text-caption text-ink-3">{p.role}</span>
                      </span>
                      <span className={cn("text-caption", p.joined ? "text-ink-2" : "text-ink-3")}>{p.status}</span>
                      <ChevronRight aria-hidden className={cn("size-4 text-ink-3", p.you && "invisible")} strokeWidth={2} />
                    </button>
                  </li>
                ))}
              </ul>
            </Section>
            <Section title="Places" about="Travel times let wegotchu check that a plan really works.">
              <ul className={LIST}>
                <Row icon={MapPin} label="Places and travel times" hint={data.places_without_travel.length ? noTravelTimes(data.places_without_travel.length) : undefined} value={placeCount(data.places_count)} onClick={() => navigate("/app/places?from=family")} />
                <Row icon={Globe} label="Time zone" value={data.timezone} />
              </ul>
            </Section>
            <Section title="AI use today" about={usage?.limit ? "When calls run out, new fixes wait until midnight. Family chat is free." : "Your household has no daily call limit. Family chat is free."}>
              <div className="rounded-2xl border border-line bg-pane px-4 py-4">
                <p className="num text-body text-ink">
                  {usage?.limit ? <>{usage.used} <span className="text-ink-3">of {usage.limit} calls</span></> : `${usage?.used ?? 0} calls`}
                </p>
                {!!usage?.limit && (
                  <div role="meter" aria-label="AI calls used today" aria-valuemin={0} aria-valuemax={usage.limit} aria-valuenow={usage.used} className="mt-2.5 h-1 overflow-hidden rounded-full bg-line">
                    <div className="h-full rounded-full bg-ink-2" style={{ width: `${Math.min(1, usage.used / usage.limit) * 100}%` }} />
                  </div>
                )}
              </div>
            </Section>
            <Section title="Recovery code" about="It gets you back in if you lose every device.">
              <ul className={LIST}>
                <Row icon={KeyRound} label="Your recovery code" hint="Make a new one if someone may have seen it" action={
                  <Button variant="outline" className={SMALL} disabled={view.pending.recovery} onClick={() => void view.rotateRecovery()}>New code</Button>
                } />
              </ul>
            </Section>
          </>
        )}
      </div>
      {person && <PersonPanel person={person} view={view} onClose={() => setOpenId(null)} onEdit={() => edit(person)} onRemove={() => { view.clearErrors(); setOpenId(null); setRemoving(person); }} />}
      {removing && <RemoveAsk person={removing} state={view} onClose={() => setRemoving(null)} />}
      {(editing || adding) && <AddPerson initial={editing ?? undefined} onClose={() => { setEditing(null); setAdding(false); }} adults={people.filter((p) => !p.is_dependent).map((p) => ({ id: p.id, name: p.name }))} onSave={(spec) => view.save(editing, spec)} pending={view.pending.save} error={view.errors.save} />}
    </LaptopShell>
  );
}
