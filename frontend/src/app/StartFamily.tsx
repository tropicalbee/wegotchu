import { useState } from "react";
import { ChevronLeft, Plus, X } from "lucide-react";
import { Avatar, AvatarFallback } from "@/components/ui/avatar";
import { Button } from "@/components/ui/button";
import { cn } from "@/lib/utils";
import { LogoMark } from "../landing/Logo";
import api, { type Api } from "./api";
import { navigate, returnTo } from "./navigation";
import { Sheet } from "./Sheet";
import { FieldError, OnboardingState } from "./OnboardingState";
import { usePeoplePlaces, type PersonSpec } from "./usePeoplePlaces";
import { useSetup } from "./useSetup";

// Design state: Sarah setting up her family, four people added, about to add one more.

const ROLES = ["Partner", "Child", "Grandparent", "Sibling", "Other"];

function Face({ name, className }: { name: string; className?: string }) {
  return (
    <Avatar className={cn("size-10 border border-line-strong", className)}>
      <AvatarFallback className="bg-raised text-body font-medium text-ink-2">{name[0]}</AvatarFallback>
    </Avatar>
  );
}

function Choice({ on, children, onClick }: { on?: boolean; children: React.ReactNode; onClick?: () => void }) {
  return (
    <button
      type="button"
      aria-pressed={on}
      onClick={onClick}
      className={cn(
        "h-control-sm rounded-full border px-3.5 text-caption transition-colors active:bg-raised",
        on ? "border-ink bg-ink text-paper" : "border-line-strong text-ink-2 hover:text-ink",
      )}
    >
      {children}
    </button>
  );
}

function Toggle({ on, label, hint, onChange }: { on?: boolean; label: string; hint: string; onChange: () => void }) {
  return (
    <label className="flex items-center gap-3 py-3">
      <span className="min-w-0 flex-1">
        <span className="block text-body text-ink">{label}</span>
        <span className="block text-caption text-ink-3">{hint}</span>
      </span>
      <button
        type="button"
        role="switch"
        aria-checked={on}
        aria-label={label}
        onClick={onChange}
        className={cn(
          "relative h-6 w-10 shrink-0 rounded-full border transition-colors",
          on ? "border-ink bg-ink" : "border-line-strong bg-raised",
        )}
      >
        <span
          className={cn(
            "absolute top-[0.1875rem] size-4 rounded-full transition-transform motion-reduce:transition-none",
            on ? "translate-x-[1.1875rem] bg-paper" : "translate-x-[0.1875rem] bg-ink-3",
          )}
        />
      </button>
    </label>
  );
}

/** The add-a-person sheet: one name, who they are, two plain questions. */
export function AddPerson({ onClose, adults = [], onSave, pending, error, initial }: { onClose: () => void; adults?: { id: string; name: string }[]; onSave: (spec: PersonSpec) => Promise<unknown>; pending?: boolean; error?: string; initial?: { name: string; role: string; can_drive: boolean } }) {
  const [name, setName] = useState(initial?.name ?? "");
  const [role, setRole] = useState(initial?.role ?? "Partner");
  const [canDrive, setCanDrive] = useState(initial?.can_drive ?? false);
  const [phone, setPhone] = useState(true);
  const [carers, setCarers] = useState<string[]>([]);
  const child = role === "Child";
  return (
    <Sheet title={initial ? "Edit a person" : "Add a person"} onClose={onClose}>
        <span aria-hidden className="mx-auto block h-1 w-9 rounded-full bg-line-strong" />
        <header className="mt-4 flex items-center">
          <h2 id="add-title" className="text-title font-semibold tracking-[-0.01em] text-ink">
            {initial ? "Edit a person" : "Add a person"}
          </h2>
          <button
            type="button"
            onClick={onClose}
            aria-label="Close"
            className="ml-auto grid size-9 place-items-center rounded-full text-ink-3 hover:bg-raised hover:text-ink"
          >
            <X className="size-[1.125rem]" strokeWidth={2} />
          </button>
        </header>

        <label htmlFor="person-name" className="mt-4 block text-caption text-ink-2">
          Name
        </label>
        <input
          id="person-name"
          maxLength={40}
          value={name}
          onChange={(event) => setName(event.target.value)}
          className="mt-1.5 h-control w-full rounded-xl border border-line-strong bg-paper px-3.5 text-field text-ink"
        />

        <FieldError message={error} />
        <p className="mt-4 text-caption text-ink-2">Who are they to you?</p>
        <div className="mt-2 flex flex-wrap gap-2">
          {ROLES.map((option) => (
            <Choice key={option} on={role === option} onClick={() => setRole(option)}>
              {option}
            </Choice>
          ))}
        </div>

        {child && !initial ? <><p className="mt-4 text-caption text-ink-2">Who looks after them?</p><div className="mt-2 flex flex-wrap gap-2">{adults.map((adult) => <Choice key={adult.id} on={carers.includes(adult.id)} onClick={() => setCarers((old) => old.includes(adult.id) ? old.filter((id) => id !== adult.id) : [...old, adult.id])}>{adult.name}</Choice>)}</div></> : <div className="mt-3 divide-y divide-line">
          <Toggle on={canDrive} onChange={() => setCanDrive(!canDrive)} label="Can drive" hint="We can ask them to cover a ride" />
          {!initial && <Toggle on={phone} onChange={() => setPhone(!phone)} label="Has a phone" hint="They get an invite and their own agent" />}
        </div>}

        <Button disabled={pending || !name.trim()} onClick={async () => { const result = await onSave(initial ? { name: name.trim(), role, can_drive: canDrive } : child ? { name: name.trim(), role, is_dependent: true, cared_for_by: carers } : { name: name.trim(), role, can_drive: canDrive, has_agent: phone }); if (result) onClose(); }} className="mt-4 h-control w-full rounded-full text-body active:opacity-85">{pending ? initial ? "Saving..." : "Adding..." : initial ? "Save" : `Add ${name || "a person"}`}</Button>
    </Sheet>
  );
}

export function StartFamily({ client = api }: { client?: Api }) {
  const [sheet, setSheet] = useState(() => new URLSearchParams(window.location.search).has("sheet"));
  const state = usePeoplePlaces(client);
  const setup = useSetup(client);
  const [family, setFamily] = useState("");
  const [yourName, setYourName] = useState("");
  const origin = returnTo();
  const me = !client.token() && yourName.trim() ? [{ person_id: "you", name: yourName.trim(), you: true, about: "Adult", invite: false, child: false }] : [];
  const people = (state.data?.checklist.people ?? []).map((p) => ({ ...p, you: p.person_id === state.data?.me?.person_id, about: p.role ?? (p.is_dependent ? "Child" : "Adult"), invite: p.has_agent, child: p.is_dependent }));
  const displayed = [...me, ...people, ...state.draftPeople.map((p, index) => ({ ...p, person_id: `draft-${index}`, you: false, about: p.role, invite: p.has_agent, child: p.is_dependent }))];
  const continueSetup = () => setup.action("continue", async () => {
    let ownId = client.session().person_id;
    if (!client.token()) { const reply = await setup.setup(family.trim(), yourName.trim(), Intl.DateTimeFormat().resolvedOptions().timeZone); if (!reply) return; ownId = reply.person_id; }
    if (ownId) await state.saveDrafts(ownId);
    navigate("/app/places");
  });

  return (
    <div className="mx-auto flex h-dvh max-w-[30rem] flex-col bg-paper sm:border-x sm:border-line">
      <header className="flex h-14 shrink-0 items-center gap-2 px-2 pt-[env(safe-area-inset-top)]">
        {!client.token() || origin ? <button
          type="button"
          aria-label="Back"
          onClick={() => navigate(client.token() ? origin! : "/app/setup")}
          className="grid size-10 place-items-center rounded-full text-ink-2 hover:bg-raised hover:text-ink"
        >
          <ChevronLeft className="size-5" strokeWidth={2} />
        </button> : <span className="w-10" />}
        <LogoMark className="mx-auto h-7 text-ink" />
        <span className="num w-10 text-right text-caption text-ink-3">1 of 3</span>
      </header>

      <main className="min-h-0 flex-1 overflow-y-auto px-5 [scrollbar-width:none] [&::-webkit-scrollbar]:hidden">
        <h1 className="mt-4 text-heading leading-tight font-semibold tracking-[-0.02em] text-ink">Who’s in your family?</h1>
        <p className="mt-2 text-body text-ink-2">
          Add everyone who shares pickups, rides and appointments. Kids too.
        </p>
        {setup.data?.provider_key_notice && <p role="note" className="mt-4 rounded-xl border border-line bg-pane px-3.5 py-3 text-caption leading-relaxed text-ink-2">{setup.data.provider_key_notice}</p>}
        <OnboardingState status={state.status} error={state.errors.load} retry={state.retry} />

        <label htmlFor="family" className="mt-7 block text-caption text-ink-2">
          Family name
        </label>
        <input
          id="family"
          value={family || state.data?.me && (state.data.me as typeof state.data.me & { household_name?: string }).household_name || ""}
          onChange={(event) => setFamily(event.target.value)}
          disabled={!!client.token()}
          className="mt-1.5 h-control w-full rounded-xl border border-line-strong bg-pane px-3.5 text-field text-ink"
        />

        {!client.token() && <>
          <label htmlFor="your-name" className="mt-4 block text-caption text-ink-2">Your name</label>
          <input id="your-name" autoComplete="given-name" maxLength={40} value={yourName} onChange={(event) => setYourName(event.target.value)} className="mt-1.5 h-control w-full rounded-xl border border-line-strong bg-pane px-3.5 text-field text-ink" />
        </>}

        <ul className="mt-7 divide-y divide-line border-y border-line">
          {displayed.map((p) => (
            <li key={p.person_id}>
              <div className="flex w-full items-center gap-3 py-3">
                <Face name={p.name} />
                <span className="min-w-0 flex-1">
                  <span className="flex items-baseline gap-2">
                    <span className="text-body font-medium text-ink">{p.name}</span>
                    {p.you && <span className="text-caption text-ink-3">You</span>}
                  </span>
                  <span className="block truncate text-caption text-ink-3">{p.about}</span>
                </span>
                {p.invite && !p.you && <span className="text-caption text-ink-3">Invite ready</span>}
                {p.child && <span className="text-caption text-ink-3">No phone</span>}
              </div>
            </li>
          ))}
        </ul>

        <button
          type="button"
          onClick={() => setSheet(true)}
          className="mt-3 flex h-12 w-full items-center gap-3 rounded-xl px-1 text-left text-body text-ink-2 hover:text-ink active:bg-pane"
        >
          <span className="grid size-10 place-items-center rounded-full border border-dashed border-line-strong">
            <Plus className="size-[1.125rem]" strokeWidth={2} />
          </span>
          Add a person
        </button>
      </main>

      <footer className="shrink-0 px-5 pt-3 pb-[max(1rem,env(safe-area-inset-bottom))]">
        <FieldError message={setup.errors.name || setup.errors.continue} />
        <Button disabled={setup.pending.continue || !client.token() && (!family.trim() || !yourName.trim())} onClick={() => void continueSetup()} className="h-control w-full rounded-full text-body active:opacity-85">
          {setup.pending.continue ? "Saving..." : `Continue with ${Math.max(1, displayed.length)} ${displayed.length > 1 ? "people" : "person"}`}
        </Button>
        <p className="mt-2.5 text-center text-caption text-ink-3">You can add people later.</p>
      </footer>

      {sheet && <AddPerson onClose={() => setSheet(false)} adults={[...me, ...people].filter((p) => !p.child).map((p) => ({ id: p.person_id, name: p.name }))} onSave={state.addPerson} pending={state.pending.name} error={state.errors.name} />}
    </div>
  );
}
