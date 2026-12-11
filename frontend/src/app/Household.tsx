import { ChevronLeft, ChevronRight, Globe, KeyRound, Link2, LogOut, MapPin, PenLine, Plus, X } from "lucide-react";
import { useCallback, useEffect, useRef, useState } from "react";
import { Avatar, AvatarFallback } from "@/components/ui/avatar";
import { cn } from "@/lib/utils";
import { LogoMark } from "../landing/Logo";
import api, { ApiError, type Api } from "./api";
import { navigate } from "./navigation";
import { Sheet } from "./Sheet";
import { AddPerson } from "./StartFamily";
import { RecoveryCode } from "./Access";
import { FieldError, OnboardingState } from "./OnboardingState";
import { useOnboarding } from "./useOnboarding";
import type { PersonSpec } from "./usePeoplePlaces";

// Design state: Sarah is the admin. Emma's invite is out, Sophie is a child, AI use is at 112 of 400 today.

type Member = {
  id: string;
  name: string;
  role: string;
  status?: string;
  joined: boolean | null;
  signed_in: boolean | null;
  you: boolean;
  admin: boolean;
  has_agent: boolean;
  is_dependent: boolean;
  can_drive: boolean;
};
type AdminView = { household_name: string | null; timezone: string; people: Member[]; places_count: number; places_without_travel: { id: string; name: string }[] };
type Usage = { used: number; limit: number; resets_at: string };

function memberStatus(person: Member) {
  if (person.you) return person.admin ? "You, the admin" : "You";
  if (!person.has_agent) return "No phone. In every plan";
  if (person.joined) return person.signed_in ? "Joined" : "Signed out";
  return "Invited, not joined yet";
}

function useHousehold(client: Api) {
  const guard = async <T,>(run: () => Promise<T>): Promise<T> => {
    try { return await run(); } catch (error) { if (error instanceof ApiError && error.status === 403) navigate("/app/settings"); throw error; }
  };
  const load = useCallback(async () => {
    try {
      const [admin, usage] = await Promise.all([client.get<AdminView>("/household/admin"), client.get<Usage>("/household/usage")]);
      return { ...admin, usage, people: admin.people.map((person) => ({ ...person, status: memberStatus(person) })) };
    } catch (error) { if (error instanceof ApiError && error.status === 403) navigate("/app/settings"); throw error; }
  }, [client]);
  const state = useOnboarding(load);
  const links = useRef(new Map<string, { code: string; created: number }>());
  const [linksByPerson, setLinksByPerson] = useState<Record<string, string>>({});
  const [recovery, setRecovery] = useState("");
  const [copiedByPerson, setCopiedByPerson] = useState<Record<string, boolean>>({});
  const copyTimers = useRef<ReturnType<typeof setTimeout>[]>([]);
  useEffect(() => () => copyTimers.current.forEach(clearTimeout), []);
  const revoke = (personId: string) => state.action("revoke", () => guard(async () => { await client.post(`/household/people/${encodeURIComponent(personId)}/revoke-tokens`, {}); await state.retry(); return true; }));
  const save = (person: Member | null, spec: PersonSpec) => state.action("save", () => guard(async () => {
    if (person) {
      const patch: Record<string, unknown> = {};
      if (spec.name !== person.name) patch.name = spec.name;
      if (spec.role !== person.role) patch.role = spec.role;
      if (spec.can_drive !== person.can_drive) patch.can_drive = spec.can_drive;
      if (Object.keys(patch).length) await client.patch(`/household/people/${encodeURIComponent(person.id)}`, patch);
    } else await client.post("/household/people", spec);
    await state.retry(); return true;
  }));
  const send = (person: Member) => state.action("send", () => guard(async () => {
    let held = links.current.get(person.id);
    if (!held || person.joined || Date.now() - held.created >= 23 * 3600000) {
      const reply = await client.post<{ code: string }>("/household/invites", { person_id: person.id });
      held = { code: reply.code, created: Date.now() }; links.current.set(person.id, held);
    }
    const url = `${location.origin}/app/join#code=${encodeURIComponent(held.code)}`;
    if (navigator.share && window.isSecureContext) {
      try { await navigator.share({ title: "Join our family", text: "Join our family on wegotchu", url }); return; }
      catch (error) { if (error instanceof Error && error.name === "AbortError") return; }
    }
    try { if (navigator.clipboard?.writeText) { await navigator.clipboard.writeText(url); setCopiedByPerson((old) => ({ ...old, [person.id]: true })); copyTimers.current.push(setTimeout(() => setCopiedByPerson((old) => ({ ...old, [person.id]: false })), 2000)); return; } } catch { /* Show a selectable link if copying is unavailable. */ }
    setLinksByPerson((old) => ({ ...old, [person.id]: url }));
  }));
  const rotateRecovery = () => state.action("recovery", () => guard(async () => { const reply = await client.post<{ recovery_code: string }>("/me/recovery-code", {}); setRecovery(reply.recovery_code); }));
  return { ...state, revoke, save, send, linksByPerson, copiedByPerson, recovery, closeRecovery: () => setRecovery(""), rotateRecovery };
}

function Face({ name, joined, size = "size-10" }: { name: string; joined?: boolean | null; size?: string }) {
  return (
    <Avatar className={cn(size, "border border-line-strong")}>
      <AvatarFallback
        className={cn("text-[0.875rem] font-medium", joined ? "bg-fix-soft text-fix-ink" : "bg-raised text-ink-2")}
      >
        {name[0]}
      </AvatarFallback>
    </Avatar>
  );
}

function Heading({ children }: { children: React.ReactNode }) {
  return <h2 className="mt-7 px-1 text-[0.8125rem] text-ink-3">{children}</h2>;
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
              <span className="block text-[0.9375rem] text-ink">{label}</span>
              {hint && <span className="block text-[0.8125rem] text-ink-3">{hint}</span>}
            </span>
            {value && <span className="num shrink-0 text-[0.8125rem] text-ink-3">{value}</span>}
            {fixed ? null : action ? (
              <span className="shrink-0 text-[0.875rem] text-ink">{action}</span>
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

/** One person's admin actions. Signing out everywhere asks once more in place before it runs. */
function PersonSheet({ person, onClose, onEdit, state }: { person: Member; onClose: () => void; onEdit: () => void; state: ReturnType<typeof useHousehold> }) {
  const [confirming, setConfirming] = useState(false);
  return (
    <Sheet title={person.name} onClose={onClose}>
        <span aria-hidden className="mx-auto block h-1 w-9 rounded-full bg-line-strong" />
        <header className="mt-4 flex items-center gap-3">
          <Face name={person.name} joined={person.joined} size="size-11" />
          <div className="min-w-0">
            <h2 id="person-title" className="text-[1.0625rem] font-semibold tracking-[-0.01em] text-ink">
              {person.name}
            </h2>
            <p className="text-[0.8125rem] text-ink-3">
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
          {person.has_agent && <li>
            <button type="button" disabled={state.pending.send} onClick={() => void state.send(person)} className="flex min-h-14 w-full items-center gap-3 py-3 text-left active:bg-raised">
              <Link2 className="size-[1.125rem] shrink-0 text-ink-2" strokeWidth={1.75} />
              <span className="min-w-0 flex-1">
                <span className="block text-[0.9375rem] text-ink">{state.pending.send ? "Sending..." : state.copiedByPerson[person.id] ? "Copied" : "Send a new link"}</span>
                <span className="block text-[0.8125rem] text-ink-3">For a new or lost phone. Works once.</span>
              </span>
              <ChevronRight className="size-4 shrink-0 text-ink-3" strokeWidth={2} />
            </button>
          </li>}
          <li>
            <button type="button" onClick={onEdit} className="flex min-h-14 w-full items-center gap-3 py-3 text-left active:bg-raised">
              <PenLine className="size-[1.125rem] shrink-0 text-ink-2" strokeWidth={1.75} />
              <span className="min-w-0 flex-1">
                <span className="block text-[0.9375rem] text-ink">Name, role and driving</span>
                <span className="block text-[0.8125rem] text-ink-3">{person.role}, {person.can_drive ? "can drive" : "can’t drive"}</span>
              </span>
              <ChevronRight className="size-4 shrink-0 text-ink-3" strokeWidth={2} />
            </button>
          </li>
        </ul>

        <FieldError message={state.errors.send || state.errors.revoke} />
        {state.linksByPerson[person.id] && <p className="mt-2 select-all break-all text-[0.8125rem] text-ink-3">{state.linksByPerson[person.id]}</p>}
        {person.has_agent && person.joined && person.signed_in && (confirming ? (
          <div className="mt-5 rounded-2xl border border-line-strong bg-raised p-4" role="alert">
            <p className="text-[0.9375rem] font-medium text-ink">Sign {person.name} out of every device?</p>
            <p className="mt-1 text-[0.8125rem] text-ink-2">
              {person.name}’s plans, private notes and agent stay. To come back, {person.name} needs a new link from you.
            </p>
            <div className="mt-3.5 flex gap-2">
              <button
                type="button"
                onClick={() => setConfirming(false)}
                className="h-10 flex-1 rounded-full border border-line-strong text-[0.875rem] text-ink-2 hover:text-ink active:bg-pane"
              >
                Keep signed in
              </button>
              <button
                type="button"
                disabled={state.pending.revoke}
                onClick={async () => { if (await state.revoke(person.id)) onClose(); }}
                className="h-10 flex-1 rounded-full bg-ink text-[0.875rem] font-medium text-paper active:opacity-85"
              >
                {state.pending.revoke ? "Signing out..." : "Sign out everywhere"}
              </button>
            </div>
          </div>
        ) : (
          <button
            type="button"
            onClick={() => setConfirming(true)}
            className="mt-4 flex h-11 w-full items-center justify-center gap-2 rounded-full text-[0.9375rem] text-ink-2 hover:text-ink active:bg-raised"
          >
            <LogOut className="size-4" strokeWidth={1.75} />
            Sign {person.name} out everywhere
          </button>
        ))}
    </Sheet>
  );
}

/** Admin only: the family's people, places, today's AI use and the recovery code. */
export function Household({ client = api }: { client?: Api }) {
  const state = useHousehold(client);
  const [open, setOpen] = useState<Member | null>(null);
  const [editing, setEditing] = useState<Member | null>(null);
  const [adding, setAdding] = useState(false);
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
        <h1 className="mx-auto text-[0.9375rem] font-semibold tracking-[-0.01em] text-ink">{state.data?.household_name || "Our family"}</h1>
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
                onClick={() => !p.you && setOpen(p)}
                disabled={p.you}
                className="flex min-h-16 w-full items-center gap-3 px-4 py-3 text-left enabled:active:bg-raised"
              >
                <Face name={p.name} joined={p.joined} />
                <span className="min-w-0 flex-1">
                  <span className="block text-[0.9375rem] text-ink">
                    {p.name} <span className="text-ink-3">· {p.role}</span>
                  </span>
                  <span className={cn("block text-[0.8125rem]", p.joined ? "text-ink-2" : "text-ink-3")}>{p.status}</span>
                </span>
                {!p.you && <ChevronRight className="size-4 shrink-0 text-ink-3" strokeWidth={2} />}
              </button>
            </li>
          ))}
          <li>
            <button type="button" onClick={() => setAdding(true)} className="flex min-h-14 w-full items-center gap-3 px-4 py-3 text-left active:bg-raised">
              <span className="grid size-10 place-items-center rounded-full border border-dashed border-line-strong">
                <Plus className="size-4 text-ink-2" strokeWidth={2} />
              </span>
              <span className="text-[0.9375rem] text-ink">Add someone</span>
            </button>
          </li>
        </ul>

        <Heading>Places</Heading>
        <Rows
          rows={[
            { icon: MapPin, label: "Places and travel times", hint: state.data?.places_without_travel.length ? `${state.data.places_without_travel.length} places have no travel times yet` : undefined, value: `${state.data?.places_count ?? 0} places`, onClick: () => navigate("/app/places") },
            { icon: Globe, label: "Time zone", value: state.data?.timezone, fixed: true },
          ]}
        />

        <Heading>AI use today</Heading>
        <section className="mt-2 rounded-2xl border border-line bg-pane px-4 py-3.5">
          <p className="flex items-baseline">
            <span className="num text-[0.9375rem] text-ink">
              {usage?.limit === 0 ? `${usage.used} calls, no daily limit` : <>{usage?.used ?? 0} <span className="text-ink-3">of {usage?.limit ?? 0} calls</span></>}
            </span>
            <span className="ml-auto text-[0.8125rem] text-ink-3">Resets at midnight</span>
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
          <p className="mt-2.5 text-[0.8125rem] text-ink-3">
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

      {open && <PersonSheet person={open} state={state} onClose={() => setOpen(null)} onEdit={() => { setEditing(open); setOpen(null); }} />}
      {(editing || adding) && <AddPerson initial={editing ?? undefined} onClose={() => { setEditing(null); setAdding(false); }} adults={(state.data?.people ?? []).filter((p) => !p.is_dependent).map((p) => ({ id: p.id, name: p.name }))} onSave={(spec) => state.save(editing, spec)} pending={state.pending.save} error={state.errors.save} />}
    </div>
  );
}
