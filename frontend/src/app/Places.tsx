import { useState } from "react";
import { ChevronLeft, Plus, X } from "lucide-react";
import { Button } from "@/components/ui/button";
import { cn } from "@/lib/utils";
import { LogoMark } from "../landing/Logo";
import api, { type Api } from "./api";
import { navigate, returnTo } from "./navigation";
import { Sheet } from "./Sheet";
import { usePeoplePlaces } from "./usePeoplePlaces";
import { noTravelTimes, seen, type Place } from "./onboarding";
import { OnboardingState, FieldError } from "./OnboardingState";

// Design state: Sarah on step 2, four places added, setting travel times for School.

const MINUTES = [5, 10, 15, 20, 25, 30, 45, 60];

const RANGE = "Use a whole number from 1 to 600 minutes";
const valid = (value: string) => Number.isInteger(Number(value)) && Number(value) >= 1 && Number(value) <= 600;

/** One place: its name, and how long it takes to each of the others. */
function PlaceSheet({ onClose, place, state }: { onClose: () => void; place: Place; state: ReturnType<typeof usePeoplePlaces> }) {
  const me = state.data?.me;
  const admin = !!me?.admin;
  const mayRename = admin || place.owner_id === me?.person_id;
  const owner = place.owner_id === null ? "Everyone’s place" : place.owner_id === me?.person_id ? "Your place"
    : `${state.data?.checklist.people.find((p) => p.person_id === place.owner_id)?.name ?? "Someone"}’s place`;
  const legs = (state.data?.places ?? []).filter((other) => other.id !== place.id).map((other) => ({ id: other.id, to: other.name, minutes: state.data?.travel.find((leg) => (leg.from_id === other.id && leg.to_id === place.id) || (leg.from_id === place.id && leg.to_id === other.id))?.minutes ?? null }));
  const [name, setName] = useState(place.name);
  const [drafts, setDrafts] = useState<Record<string, string>>({});
  const [other, setOther] = useState<Record<string, boolean>>({});
  const [open, setOpen] = useState(() => legs.find((leg) => leg.minutes === null)?.id ?? "");
  const [problem, setProblem] = useState("");
  const [failed, setFailed] = useState<{ key: string; label: string } | null>(null);
  const shown = problem || (failed && state.errors[failed.key] ? `${failed.label}: ${state.errors[failed.key]}` : "");

  const save = async () => {
    setProblem(""); setFailed(null);
    const newName = name.trim();
    if (mayRename && !newName) { setProblem("Give this place a name."); return; }
    // An emptied time counts as a change, so it is refused and not quietly dropped.
    const changed = legs.filter((leg) => drafts[leg.id] !== undefined && (drafts[leg.id] ? Number(drafts[leg.id]) !== leg.minutes : leg.minutes !== null));
    const wrong = changed.find((leg) => !valid(drafts[leg.id]));
    if (wrong) { setOpen(wrong.id); setProblem(RANGE); return; }
    if (mayRename && newName !== place.name && !await state.renamePlace(place.id, newName)) { setFailed({ key: `rename:${place.id}`, label: "Name" }); return; }
    for (const leg of changed) {
      if (!await state.travel(leg.id, place.id, Number(drafts[leg.id]))) { setFailed({ key: `travel:${leg.id}:${place.id}`, label: `Time to ${leg.to}` }); return; }
    }
    onClose();
  };
  const pill = (on: boolean) => cn("num h-control-sm shrink-0 rounded-full border px-3 text-caption transition-colors active:bg-raised", on ? "border-ink bg-ink text-paper" : "border-line-strong text-ink-2 hover:text-ink");

  return (
    <Sheet title={place.name} onClose={onClose}>
      <div className="flex max-h-[85dvh] flex-col">
        <span aria-hidden className="mx-auto block h-1 w-9 shrink-0 rounded-full bg-line-strong" />
        <header className="mt-3 flex shrink-0 items-center">
          <div className="min-w-0">
            <h2 className="text-title font-semibold tracking-[-0.01em] text-ink">{place.name}</h2>
            <p className="text-caption text-ink-3">{owner}</p>
          </div>
          <button type="button" onClick={onClose} aria-label="Close" className="-mr-2.5 ml-auto grid size-11 shrink-0 place-items-center rounded-full text-ink-3 hover:text-ink">
            <X className="size-[1.125rem]" strokeWidth={2} />
          </button>
        </header>
        <div className="min-h-0 flex-1 overflow-y-auto">
          {mayRename && <>
            <label htmlFor="place-edit-name" className="mt-3 block text-caption text-ink-2">Name</label>
            <input id="place-edit-name" value={name} maxLength={60} onChange={(event) => setName(event.target.value)} className="mt-1.5 h-control w-full rounded-xl border border-line-strong bg-paper px-3.5 text-field text-ink" />
            <p className="mt-1.5 text-caption text-ink-3">Use the name your calendar uses, so events match it.</p>
          </>}
          {legs.length > 0 && <p className="mt-5 mb-1.5 text-caption text-ink-2">How long from here?</p>}
          <ul className="divide-y divide-line overflow-hidden rounded-2xl border border-line bg-paper/40 empty:hidden">
            {legs.map((leg) => {
              const value = drafts[leg.id] ?? leg.minutes?.toString() ?? "";
              const custom = !!other[leg.id] || (value !== "" && !MINUTES.includes(Number(value)));
              const time = <>
                <span className="text-ink">{leg.to}</span>
                <span className={cn("num ml-auto", value ? "text-ink-2" : "text-ink-3")}>{value ? `${value} min` : "Not set"}</span>
              </>;
              if (!admin) return <li key={leg.id} className="flex min-h-12 items-center px-4 py-3 text-body">{time}</li>;
              return (
                <li key={leg.id}>
                  <button type="button" aria-expanded={open === leg.id} onClick={() => setOpen(open === leg.id ? "" : leg.id)} className="flex min-h-12 w-full items-center px-4 py-3 text-left text-body">{time}</button>
                  {open === leg.id && <div className="px-4 pb-3">
                    <div className="flex gap-1.5 overflow-x-auto [scrollbar-width:none]">
                      {MINUTES.map((m) => <button key={m} type="button" aria-pressed={!custom && Number(value) === m} onClick={() => { setDrafts((old) => ({ ...old, [leg.id]: String(m) })); setOther((old) => ({ ...old, [leg.id]: false })); }} className={pill(!custom && Number(value) === m)}>{m}</button>)}
                      <button type="button" aria-pressed={custom} onClick={() => setOther((old) => ({ ...old, [leg.id]: true }))} className={pill(custom)}>Other</button>
                    </div>
                    {custom && <input type="number" aria-label={`Minutes to ${leg.to}`} min={1} max={600} value={value} onChange={(event) => { setDrafts((old) => ({ ...old, [leg.id]: event.target.value })); setOther((old) => ({ ...old, [leg.id]: true })); setProblem(""); }} className="mt-1.5 h-control w-full rounded-xl border border-line-strong bg-paper px-3.5 text-field text-ink" />}
                  </div>}
                </li>
              );
            })}
          </ul>
        </div>
        <FieldError message={shown} />
        {(mayRename || admin) && <Button disabled={Object.values(state.pending).some(Boolean)} onClick={() => void save()} className="mt-5 h-control w-full shrink-0 rounded-full text-body active:opacity-85">Save</Button>}
      </div>
    </Sheet>
  );
}

/** Somewhere else: a name, whose place it is, and how far it is from home. */
function AddPlace({ onClose, state }: { onClose: () => void; state: ReturnType<typeof usePeoplePlaces> }) {
  const [name, setName] = useState("");
  const [owner, setOwner] = useState<string | null>(null);
  const [minutes, setMinutes] = useState<number | null>(null);
  const [created, setCreated] = useState<string | null>(null);
  const home = state.data?.places.find((place) => place.name.toLowerCase() === "home");
  const owners = [{ id: null, name: "Everyone’s" }, ...(state.data?.checklist.people ?? []).filter((p) => !p.is_dependent).map((p) => ({ id: p.person_id, name: p.name }))];
  const save = async () => {
    const id = created ?? (await state.addPlace(name, owner))?.id;
    if (!id) return;
    setCreated(id);
    if (home && minutes && !await state.travel(home.id, id, minutes)) return;
    onClose();
  };
  return (
    <Sheet title="Add a place" onClose={onClose}>
        <span aria-hidden className="mx-auto block h-1 w-9 rounded-full bg-line-strong" />
        <header className="mt-4 flex items-center">
          <h2 id="place-title" className="text-title font-semibold tracking-[-0.01em] text-ink">
            Add a place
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

        <label htmlFor="place-name" className="mt-4 block text-caption text-ink-2">
          Name
        </label>
        <input
          id="place-name"
          value={name}
          onChange={(event) => setName(event.target.value)}
          className="mt-1.5 h-control w-full rounded-xl border border-line-strong bg-paper px-3.5 text-field text-ink"
        />
        <p className="mt-1.5 text-caption text-ink-3">Use the name your calendar uses, so events match it.</p>

        <p className="mt-4 text-caption text-ink-2">Whose place is it?</p>
        <div className="mt-2 flex flex-wrap gap-2">
          {owners.map((who) => (
            <button
              key={who.id ?? "everyone"}
              type="button"
              aria-pressed={who.id === owner}
              onClick={() => setOwner(who.id)}
              className={cn(
                "h-control-sm rounded-full border px-3.5 text-caption transition-colors active:bg-raised",
                who.id === owner ? "border-ink bg-ink text-paper" : "border-line-strong text-ink-2 hover:text-ink",
              )}
            >
              {who.name}
            </button>
          ))}
        </div>

        <p className="mt-4 flex items-baseline text-caption text-ink-2">
          From home
          <span className="num ml-auto text-ink-3">{minutes ? `${minutes} min` : "Not set"}</span>
        </p>
        <div className="-mx-5 mt-2 flex gap-1.5 overflow-x-auto px-5 [scrollbar-width:none]">
          {MINUTES.map((m) => (
            <button
              key={m}
              type="button"
              aria-pressed={m === minutes}
              disabled={!home}
              onClick={() => setMinutes(m)}
              className={cn(
                "num h-control-sm shrink-0 rounded-full border px-3 text-caption transition-colors active:bg-raised",
                m === minutes ? "border-ink bg-ink text-paper" : "border-line-strong text-ink-2 hover:text-ink",
              )}
            >
              {m}
            </button>
          ))}
        </div>

        <FieldError message={state.errors.place || Object.values(state.errors).find(Boolean)} />
        <Button disabled={!name.trim() || Object.values(state.pending).some(Boolean)} onClick={() => void save()} className="mt-5 h-control w-full rounded-full text-body active:opacity-85">{state.pending.place ? "Adding..." : `Add ${name || "a place"}`}</Button>
        <p className="mt-2.5 text-center text-caption text-ink-3">You can add times from other places after.</p>
    </Sheet>
  );
}

export function Places({ client = api }: { client?: Api }) {
  const state = usePeoplePlaces(client);
  const origin = returnTo();
  const [sheet, setSheet] = useState<string | null>(null);
  const editing = state.data?.places.find((place) => place.id === sheet);
  const [adding, setAdding] = useState(() => new URLSearchParams(window.location.search).has("add"));
  // A sheet opens clean: what failed before belongs to the last one.
  const clearErrors = () => state.setErrors((old) => ({ load: old.load ?? "" }));

  return (
    <div className="mx-auto flex h-dvh max-w-[30rem] flex-col bg-paper sm:border-x sm:border-line">
      <header className="flex h-14 shrink-0 items-center gap-2 px-2 pt-[env(safe-area-inset-top)]">
        <button
          type="button"
          aria-label="Back"
          onClick={() => navigate(origin ?? "/app/start")}
          className="grid size-10 place-items-center rounded-full text-ink-2 hover:bg-raised hover:text-ink"
        >
          <ChevronLeft className="size-5" strokeWidth={2} />
        </button>
        <LogoMark className="mx-auto h-7 text-ink" />
        <span className="num w-10 text-right text-caption text-ink-3">{!origin && "2 of 3"}</span>
      </header>

      <main className="min-h-0 flex-1 overflow-y-auto px-5 [scrollbar-width:none] [&::-webkit-scrollbar]:hidden">
        <h1 className="mt-4 text-heading leading-tight font-semibold tracking-[-0.02em] text-ink">Where does your day go?</h1>
        <p className="mt-2 text-body text-ink-2">
          Travel times let us check a plan really works, not just that the hours are free.
        </p>

        <OnboardingState status={state.status} error={state.errors.load} retry={state.retry} />
        <FieldError message={state.errors.place} />
        <ul className="mt-7 divide-y divide-line border-y border-line">
          {(state.data?.places ?? []).map((p) => (
            <li key={p.id}>
              <button
                type="button"
                onClick={() => { clearErrors(); setSheet(p.id); }}
                className="flex w-full items-center gap-3 py-3.5 text-left active:bg-pane"
              >
                <span className="min-w-0 flex-1">
                  <span className="block text-body font-medium text-ink">{p.name}</span>
                  <span className={cn("block text-caption", state.data?.checklist.places_without_travel.some((place) => place.id === p.id) ? "text-ink-2" : "text-ink-3")}>{state.data?.checklist.places_without_travel.some((place) => place.id === p.id) ? "Add travel times" : "Travel times added"}</span>
                </span>
                <ChevronLeft className="size-4 rotate-180 text-ink-3" strokeWidth={2} />
              </button>
            </li>
          ))}
        </ul>

        <p className="mt-6 text-caption text-ink-2">Add more</p>
        <div className="mt-2 flex flex-wrap gap-2">
          {(state.data?.suggestions ?? []).map(({ name, owner_id }) => (
            <button
              key={name}
              type="button"
              disabled={state.pending.place}
              onClick={() => void state.addPlace(name, owner_id)}
              className="flex h-control-sm items-center gap-1.5 rounded-full border border-dashed border-line-strong pr-3.5 pl-3 text-caption text-ink-2 transition-colors hover:text-ink active:bg-raised"
            >
              <Plus className="size-3.5" strokeWidth={2.25} />
              {name}
            </button>
          ))}
          <button
            type="button"
            onClick={() => { clearErrors(); setAdding(true); }}
            className="flex h-control-sm items-center gap-1.5 rounded-full border border-dashed border-line-strong pr-3.5 pl-3 text-caption text-ink-2 transition-colors hover:text-ink active:bg-raised"
          >
            <Plus className="size-3.5" strokeWidth={2.25} />
            Somewhere else
          </button>
        </div>
      </main>

      <footer className="shrink-0 px-5 pt-3 pb-[max(1rem,env(safe-area-inset-bottom))]">
        <Button onClick={() => { seen("places_visited", true); navigate(origin ?? "/app/invites"); }} className="h-control w-full rounded-full text-body active:opacity-85">{origin ? "Done" : "Continue"}</Button>
        {!!state.data?.checklist.places_without_travel.length && <p className="mt-2.5 text-center text-caption text-ink-3">{noTravelTimes(state.data.checklist.places_without_travel.length)}. You can add them later.</p>}
      </footer>

      {editing && <PlaceSheet key={editing.id} place={editing} state={state} onClose={() => setSheet(null)} />}
      {adding && <AddPlace state={state} onClose={() => setAdding(false)} />}
    </div>
  );
}
