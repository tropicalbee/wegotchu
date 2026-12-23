import { ChevronLeft, ChevronRight, Globe, KeyRound, Link2, LogOut, MapPin, PenLine, Plus, X } from "lucide-react";
import { useState } from "react";
import { Avatar, AvatarFallback } from "@/components/ui/avatar";
import { cn } from "@/lib/utils";
import { LogoMark } from "../landing/Logo";
import api, { type Api } from "./api";
import { navigate } from "./navigation";
import { Sheet } from "./Sheet";
import { OUTLINE, SheetTop } from "./PlanSheets";
import { ReachNote } from "./ReachNote";
import { SwitchRow } from "./Switch";
import { Button } from "@/components/ui/button";
import { AddPerson } from "./StartFamily";
import { RecoveryCode } from "./Access";
import { FieldError, OnboardingState } from "./OnboardingState";
import { COPY_FAILED } from "./copy";
import { noTravelTimes, placeCount } from "./onboarding";
import { useHousehold, type Member } from "./useHousehold";

function Face({ name, joined, size = "size-10" }: { name: string; joined?: boolean | null; size?: string }) {
  return (
    <Avatar className={cn(size, "border border-line-strong")}>
      <AvatarFallback
        className={cn("text-body font-medium", joined ? "bg-fix-soft text-fix-ink" : "bg-raised text-ink-2")}
      >
        {name[0]}
      </AvatarFallback>
    </Avatar>
  );
}

function Heading({ children }: { children: React.ReactNode }) {
  return <h2 className="mt-7 px-1 text-caption text-ink-3">{children}</h2>;
}

type Row = { icon: typeof Link2; label: string; hint?: string; value?: string; action?: string; fixed?: boolean; onClick?: () => void; pending?: boolean };

function Rows({ rows }: { rows: Row[] }) {
  return (
    <ul className="mt-2 divide-y divide-line overflow-hidden rounded-2xl border border-line bg-pane">
      {rows.map(({ icon: Icon, label, hint, value, action, fixed, onClick, pending }) => {
        const body = (
          <>
            <Icon className="size-[1.125rem] shrink-0 text-ink-2" strokeWidth={1.75} />
            <span className="min-w-0 flex-1">
              <span className="block text-body text-ink">{label}</span>
              {hint && <span className="block text-caption text-ink-3">{hint}</span>}
            </span>
            {value && <span className="num shrink-0 text-caption text-ink-3">{value}</span>}
            {fixed ? null : action ? (
              <span className="shrink-0 text-body text-ink">{action}</span>
            ) : (
              <ChevronRight className="size-4 shrink-0 text-ink-3" strokeWidth={2} />
            )}
          </>
        );
        return (
          <li key={label}>
            {fixed ? (
              <div className="flex min-h-14 items-center gap-3 px-4 py-3">{body}</div>
            ) : (
              <button type="button" onClick={onClick} disabled={pending} className="flex min-h-14 w-full items-center gap-3 px-4 py-3 text-left active:bg-raised">
                {body}
              </button>
            )}
          </li>
        );
      })}
    </ul>
  );
}

/** What went wrong with this person's link or sign-out, with the link to select by hand. */
export function LinkTrouble({ person, state }: { person: Member; state: ReturnType<typeof useHousehold> }) {
  return (
    <>
      <FieldError message={state.errors.send || state.errors.revoke} />
      {state.linksByPerson[person.id] && <p role="alert" className="mt-2 text-caption text-ink-2">{COPY_FAILED}</p>}
      {state.linksByPerson[person.id] && <p className="mt-2 select-all break-all text-caption text-ink-3">{state.linksByPerson[person.id]}</p>}
    </>
  );
}

/** An admin cannot send a link to someone signed in, or they could sign in as them. */
export const signedInLine = (name: string) => `Lost their phone? Sign ${name} out everywhere first, then a new link works.`;
export const isSignedIn = (person: Member) => Boolean(person.joined && person.signed_in);

/** Signing out everywhere asks once more in place before it runs. */
export function SignOutEverywhere({ person, state, onDone }: { person: Member; state: ReturnType<typeof useHousehold>; onDone: () => void }) {
  const [confirming, setConfirming] = useState(false);
  if (!(person.has_agent && person.joined && person.signed_in)) return null;
  return confirming ? (
    <div className="mt-5 rounded-2xl border border-line-strong bg-raised p-4" role="alert">
      <p className="text-body font-medium text-ink">Sign {person.name} out of every device?</p>
      <p className="mt-1 text-caption text-ink-2">
        {person.name}’s plans, private notes and agent stay. To come back, {person.name} needs a new link from you.
      </p>
      <div className="mt-3.5 flex gap-2">
        <button
          type="button"
          onClick={() => setConfirming(false)}
          className="h-control flex-1 rounded-full border border-line-strong text-body text-ink-2 hover:text-ink active:bg-pane"
        >
          Keep signed in
        </button>
        <button
          type="button"
          disabled={state.pending.revoke}
          onClick={async () => { if (await state.revoke(person.id)) onDone(); }}
          className="h-control flex-1 rounded-full bg-ink text-body font-medium text-paper active:opacity-85"
        >
          {state.pending.revoke ? "Signing out..." : "Sign out everywhere"}
        </button>
      </div>
    </div>
  ) : (
    <button
      type="button"
      onClick={() => setConfirming(true)}
      className="mt-4 flex h-control w-full items-center justify-center gap-2 rounded-full text-body text-ink-2 hover:text-ink active:bg-raised"
    >
      <LogOut className="size-4" strokeWidth={1.75} />
      Sign {person.name} out everywhere
    </button>
  );
}

/** Whether this adult can manage the family, and the quiet way out of it. Never shown for yourself. */
export function ManagePerson({ person, state, onRemove }: { person: Member; state: ReturnType<typeof useHousehold>; onRemove: () => void }) {
  if (person.you) return null;
  return (
    <>
      {person.has_agent && !person.is_dependent && (
        <SwitchRow className="mt-3" label="Can manage the family" on={person.admin} disabled={state.pending.admin} onChange={() => void state.setAdmin(person.id, !person.admin)} />
      )}
      <FieldError message={state.errors.admin} />
      <button type="button" onClick={onRemove} className="mt-4 h-control w-full rounded-full text-body text-ink-3 hover:text-ink active:bg-raised">Remove from the family</button>
    </>
  );
}

export function RemoveAsk({ person, state, onClose }: { person: Member; state: ReturnType<typeof useHousehold>; onClose: () => void }) {
  return (
    <Sheet title={`Remove ${person.name}?`} onClose={onClose}>
      <SheetTop title={`Remove ${person.name}?`} onClose={onClose} />
      <p className="mt-2 text-body text-ink-2 [text-wrap:pretty]">Their plans leave the calendar, they are signed out, and their private notes can never be read again. What they did for the family stays.</p>
      <FieldError message={state.errors.remove} />
      <div className="mt-5 grid grid-cols-2 gap-3">
        <Button variant="outline" onClick={onClose} className={OUTLINE}>Keep {person.name}</Button>
        <Button disabled={state.pending.remove} onClick={async () => { if (await state.removePerson(person.id)) onClose(); }} className="h-control rounded-full text-body">Remove</Button>
      </div>
    </Sheet>
  );
}

/** One person's admin actions on a phone. */
function PersonSheet({ person, onClose, onEdit, onRemove, state }: { person: Member; onClose: () => void; onEdit: () => void; onRemove: () => void; state: ReturnType<typeof useHousehold> }) {
  return (
    <Sheet title={person.name} onClose={onClose}>
        <span aria-hidden className="mx-auto block h-1 w-9 rounded-full bg-line-strong" />
        <header className="mt-4 flex items-center gap-3">
          <Face name={person.name} joined={person.joined} size="size-11" />
          <div className="min-w-0">
            <h2 id="person-title" className="text-title font-semibold tracking-[-0.01em] text-ink">
              {person.name}
            </h2>
            <p className="text-caption text-ink-3">
              {person.role} · {person.status}
            </p>
          </div>
          <button
            type="button"
            onClick={onClose}
            aria-label="Close"
            className="-mt-1 ml-auto grid size-9 place-items-center rounded-full text-ink-3 hover:bg-raised hover:text-ink"
          >
            <X className="size-[1.125rem]" strokeWidth={2} />
          </button>
        </header>

        <ul className="mt-4 divide-y divide-line border-y border-line">
          {person.has_agent && !isSignedIn(person) && <li>
            <button type="button" disabled={state.pending.send} onClick={() => void state.send(person)} className="flex min-h-14 w-full items-center gap-3 py-3 text-left active:bg-raised">
              <Link2 className="size-[1.125rem] shrink-0 text-ink-2" strokeWidth={1.75} />
              <span className="min-w-0 flex-1">
                <span className="block text-body text-ink">{state.pending.send ? "Sending..." : state.copiedByPerson[person.id] ? "Copied" : "Send a new link"}</span>
                <span className="block text-caption text-ink-3">For a new or lost phone. Works once.</span>
              </span>
              <ChevronRight className="size-4 shrink-0 text-ink-3" strokeWidth={2} />
            </button>
          </li>}
          <li>
            <button type="button" onClick={onEdit} className="flex min-h-14 w-full items-center gap-3 py-3 text-left active:bg-raised">
              <PenLine className="size-[1.125rem] shrink-0 text-ink-2" strokeWidth={1.75} />
              <span className="min-w-0 flex-1">
                <span className="block text-body text-ink">Name, role and driving</span>
                <span className="block text-caption text-ink-3">{person.role}, {person.can_drive ? "can drive" : "can’t drive"}</span>
              </span>
              <ChevronRight className="size-4 shrink-0 text-ink-3" strokeWidth={2} />
            </button>
          </li>
        </ul>

        {person.has_agent && isSignedIn(person) && <p className="mt-3 text-caption text-ink-2">{signedInLine(person.name)}</p>}
        <LinkTrouble person={person} state={state} />
        <SignOutEverywhere person={person} state={state} onDone={onClose} />
        {person.has_agent && !isSignedIn(person) && <ReachNote />}
        <ManagePerson person={person} state={state} onRemove={onRemove} />
    </Sheet>
  );
}

/** Admin only: the family's people, places, today's AI use and the recovery code. */
export function Household({ client = api }: { client?: Api }) {
  const state = useHousehold(client);
  const [opened, setOpen] = useState<Member | null>(null);
  // The reloaded row, so the sheet's status follows a new link.
  const open = opened && (state.data?.people.find((p) => p.id === opened.id) ?? opened);
  const [editing, setEditing] = useState<Member | null>(null);
  const [adding, setAdding] = useState(false);
  const [removing, setRemoving] = useState<Member | null>(null);
  const usage = state.data?.usage;
  const share = usage?.limit ? Math.min(1, usage.used / usage.limit) : 0;
  if (state.recovery) return <RecoveryCode code={state.recovery} onSaved={state.closeRecovery} />;

  return (
    <div className="mx-auto flex h-dvh max-w-[30rem] flex-col bg-paper sm:border-x sm:border-line">
      <header className="flex h-14 shrink-0 items-center gap-2 px-2 pt-[env(safe-area-inset-top)]">
        <button
          type="button"
          aria-label="Back to settings"
          onClick={() => navigate("/app/settings")}
          className="grid size-10 place-items-center rounded-full text-ink-2 hover:bg-raised hover:text-ink"
        >
          <ChevronLeft className="size-5" strokeWidth={2} />
        </button>
        <h1 className="mx-auto text-body font-semibold tracking-[-0.01em] text-ink">{state.data?.household_name || "Our family"}</h1>
        <LogoMark className="mr-2.5 size-[1.375rem] text-ink" />
      </header>

      <main className="min-h-0 flex-1 overflow-y-auto px-4 pb-8 [scrollbar-width:none] [&::-webkit-scrollbar]:hidden">
        <OnboardingState status={state.status} error={state.errors.load} retry={state.retry} />
        <FieldError message={state.errors.recovery} />
        <Heading>People</Heading>
        <ul className="mt-2 divide-y divide-line overflow-hidden rounded-2xl border border-line bg-pane">
          {(state.data?.people ?? []).map((p) => (
            <li key={p.id}>
              <button
                type="button"
                onClick={() => { if (p.you) return; state.clearErrors(); setOpen(p); }}
                disabled={p.you}
                className="flex min-h-16 w-full items-center gap-3 px-4 py-3 text-left enabled:active:bg-raised"
              >
                <Face name={p.name} joined={p.joined} />
                <span className="min-w-0 flex-1">
                  <span className="block text-body text-ink">
                    {p.name}
                  </span>
                  <span className="block text-caption text-ink-3">{p.role}</span>
                  <span className={cn("block text-caption", p.joined ? "text-ink-2" : "text-ink-3")}>{p.status}</span>
                </span>
                {!p.you && <ChevronRight className="size-4 shrink-0 text-ink-3" strokeWidth={2} />}
              </button>
            </li>
          ))}
          <li>
            <button type="button" onClick={() => { state.clearErrors(); setAdding(true); }} className="flex min-h-14 w-full items-center gap-3 px-4 py-3 text-left active:bg-raised">
              <span className="grid size-10 place-items-center rounded-full border border-dashed border-line-strong">
                <Plus className="size-4 text-ink-2" strokeWidth={2} />
              </span>
              <span className="text-body text-ink">Add someone</span>
            </button>
          </li>
        </ul>

        <Heading>Places</Heading>
        <Rows
          rows={[
            { icon: MapPin, label: "Places and travel times", hint: state.data?.places_without_travel.length ? noTravelTimes(state.data.places_without_travel.length) : undefined, value: placeCount(state.data?.places_count ?? 0), onClick: () => navigate("/app/places?from=family") },
            { icon: Globe, label: "Time zone", value: state.data?.timezone, fixed: true },
          ]}
        />

        <Heading>AI use today</Heading>
        <section className="mt-2 rounded-2xl border border-line bg-pane px-4 py-3.5">
          <p className="flex items-baseline">
            <span className="num text-body text-ink">
              {usage?.limit === 0 ? `${usage.used} calls, no daily limit` : <>{usage?.used ?? 0} <span className="text-ink-3">of {usage?.limit ?? 0} calls</span></>}
            </span>
            <span className="ml-auto text-caption text-ink-3">Resets at midnight</span>
          </p>
          {!!usage?.limit && <div
            role="meter"
            aria-label="AI calls used today"
            aria-valuemin={0}
            aria-valuemax={usage.limit}
            aria-valuenow={usage.used}
            className="mt-2.5 h-1 overflow-hidden rounded-full bg-line"
          >
            <div className="h-full rounded-full bg-ink-2" style={{ width: `${share * 100}%` }} />
          </div>}
          <p className="mt-2.5 text-caption text-ink-3">
            {usage?.limit ? "When calls run out, new fixes wait until midnight." : "Your household has no daily call limit."}
          </p>
        </section>

        <Heading>Admin</Heading>
        <Rows
          rows={[
            {
              icon: KeyRound,
              label: "Recovery code",
              hint: "Make a new one if someone may have seen it",
              action: "New code",
              onClick: () => void state.rotateRecovery(),
              pending: state.pending.recovery,
            },
          ]}
        />
      </main>

      {open && <PersonSheet person={open} state={state} onClose={() => setOpen(null)} onEdit={() => { state.clearErrors(); setEditing(open); setOpen(null); }} onRemove={() => { state.clearErrors(); setRemoving(open); setOpen(null); }} />}
      {removing && <RemoveAsk person={removing} state={state} onClose={() => setRemoving(null)} />}
      {(editing || adding) && <AddPerson initial={editing ?? undefined} onClose={() => { setEditing(null); setAdding(false); }} adults={(state.data?.people ?? []).filter((p) => !p.is_dependent).map((p) => ({ id: p.id, name: p.name }))} onSave={(spec) => state.save(editing, spec)} pending={state.pending.save} error={state.errors.save} />}
    </div>
  );
}
