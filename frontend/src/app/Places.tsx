import { useState } from "react";
import { ChevronLeft, Plus, X } from "lucide-react";
import { Button } from "@/components/ui/button";
import { cn } from "@/lib/utils";
import { LogoMark } from "../landing/Logo";
import api, { type Api } from "./api";
import { navigate } from "./navigation";
import { Sheet } from "./Sheet";
import { usePeoplePlaces } from "./usePeoplePlaces";
import { type Place } from "./onboarding";
import { OnboardingState, FieldError } from "./OnboardingState";

// Design state: Sarah on step 2, four places added, setting travel times for School.

const MINUTES = [5, 10, 15, 20, 30, 45];

/** How long between this place and the others: one row per place, tap a time. */
function TravelSheet({ onClose, place, state }: { onClose: () => void; place: Place; state: ReturnType<typeof usePeoplePlaces> }) {
  const [custom, setCustom] = useState<Record<string, string>>({});
  const [errors, setErrors] = useState<Record<string, string>>({});
  const legs = (state.data?.places ?? []).filter((other) => other.id !== place.id).map((other) => ({ id: other.id, to: other.name, minutes: state.data?.travel.find((leg) => leg.from_id === other.id && leg.to_id === place.id)?.minutes ?? null }));
  const save = async () => {
    for (const [id, value] of Object.entries(custom)) {
      const minutes = Number(value);
      if (!Number.isInteger(minutes) || minutes < 1 || minutes > 600) { setErrors((old) => ({ ...old, [id]: "Use a whole number from 1 to 600 minutes" })); return; }
      if (!await state.travel(id, place.id, minutes)) return;
    }
    onClose();
  };
  return (
    <Sheet title={`Getting to ${place.name}`} onClose={onClose}>
        <span aria-hidden className="mx-auto block h-1 w-9 rounded-full bg-line-strong" />
        <header className="mt-4 flex items-start">
          <div>
            <h2 id="travel-title" className="text-[1.0625rem] font-semibold tracking-[-0.01em] text-ink">
              Getting to {place.name}
            </h2>
            <p className="mt-0.5 text-[0.8125rem] text-ink-3">By car, on a normal day. A guess is fine.</p>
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

        <ul className="mt-3 divide-y divide-line">
          {legs.map((leg) => (
            <li key={leg.id} className="py-3">
              <p className="flex items-baseline">
                <span className="text-[0.9375rem] text-ink">From {leg.to}</span>
                <span className="num ml-auto text-[0.8125rem] text-ink-3">
                  {leg.minutes ? `${leg.minutes} min` : "Not set"}
                </span>
              </p>
              <div className="-mx-5 mt-2 flex gap-1.5 overflow-x-auto px-5 [scrollbar-width:none]">
                {MINUTES.map((m) => (
                  <button
                    key={m}
                    type="button"
                    aria-pressed={leg.minutes === m}
                    disabled={state.pending[`travel:${leg.id}:${place.id}`]}
                    onClick={() => void state.travel(leg.id, place.id, m)}
                    className={cn(
                      "num h-8 shrink-0 rounded-full border px-3 text-[0.8125rem] transition-colors active:bg-raised",
                      leg.minutes === m ? "border-ink bg-ink text-paper" : "border-line-strong text-ink-2 hover:text-ink",
                    )}
                  >
                    {m}
                  </button>
                ))}
                {(() => {
                  const custom = leg.minutes !== null && !MINUTES.includes(leg.minutes);
                  return (
                    <button
                      type="button"
                      aria-pressed={custom}
                      onClick={() => setCustom((old) => ({ ...old, [leg.id]: leg.minutes?.toString() ?? "" }))}
                      className={cn(
                        "num h-8 shrink-0 rounded-full border px-3 text-[0.8125rem] transition-colors active:bg-raised",
                        custom ? "border-ink bg-ink text-paper" : "border-line-strong text-ink-2 hover:text-ink",
                      )}
                    >
                      {custom ? leg.minutes : "Other"}
                    </button>
                  );
                })()}
              </div>
              {Object.hasOwn(custom, leg.id) && <input type="number" aria-label={`Minutes from ${leg.to}`} min={1} max={600} value={custom[leg.id]} onChange={(event) => { setCustom((old) => ({ ...old, [leg.id]: event.target.value })); const value = Number(event.target.value); setErrors((old) => ({ ...old, [leg.id]: Number.isInteger(value) && value >= 1 && value <= 600 ? "" : "Use a whole number from 1 to 600 minutes" })); }} className="mt-1.5 h-11 w-full rounded-xl border border-line-strong bg-paper px-3.5 text-[1rem] text-ink" />}
              <FieldError message={errors[leg.id] || state.errors[`travel:${leg.id}:${place.id}`]} />
            </li>
          ))}
        </ul>

        <Button disabled={Object.values(state.pending).some(Boolean)} onClick={() => void save()} className="mt-3 h-11 w-full rounded-full text-[0.9375rem] active:opacity-85">Save</Button>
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
          <h2 id="place-title" className="text-[1.0625rem] font-semibold tracking-[-0.01em] text-ink">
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

        <label htmlFor="place-name" className="mt-4 block text-[0.8125rem] text-ink-2">
          Name
        </label>
        <input
          id="place-name"
          value={name}
          onChange={(event) => setName(event.target.value)}
          className="mt-1.5 h-11 w-full rounded-xl border border-line-strong bg-paper px-3.5 text-[1rem] text-ink"
        />
        <p className="mt-1.5 text-[0.8125rem] text-ink-3">Use the name your calendar uses, so events match it.</p>

        <p className="mt-4 text-[0.8125rem] text-ink-2">Whose place is it?</p>
        <div className="mt-2 flex flex-wrap gap-2">
          {owners.map((who) => (
            <button
              key={who.id ?? "everyone"}
              type="button"
              aria-pressed={who.id === owner}
              onClick={() => setOwner(who.id)}
              className={cn(
                "h-9 rounded-full border px-3.5 text-[0.875rem] transition-colors active:bg-raised",
                who.id === owner ? "border-ink bg-ink text-paper" : "border-line-strong text-ink-2 hover:text-ink",
              )}
            >
              {who.name}
            </button>
          ))}
        </div>

        <p className="mt-4 flex items-baseline text-[0.8125rem] text-ink-2">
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
                "num h-8 shrink-0 rounded-full border px-3 text-[0.8125rem] transition-colors active:bg-raised",
                m === minutes ? "border-ink bg-ink text-paper" : "border-line-strong text-ink-2 hover:text-ink",
              )}
            >
              {m}
            </button>
          ))}
        </div>

        <FieldError message={state.errors.place || Object.values(state.errors).find(Boolean)} />
        <Button disabled={!name.trim() || Object.values(state.pending).some(Boolean)} onClick={() => void save()} className="mt-5 h-11 w-full rounded-full text-[0.9375rem] active:opacity-85">{state.pending.place ? "Adding..." : `Add ${name || "a place"}`}</Button>
        <p className="mt-2.5 text-center text-[0.8125rem] text-ink-3">You can add times from other places after.</p>
    </Sheet>
  );
}

export function Places({ client = api }: { client?: Api }) {
  const state = usePeoplePlaces(client);
  const [sheet, setSheet] = useState<Place | null>(null);
  const [adding, setAdding] = useState(() => new URLSearchParams(window.location.search).has("add"));

  return (
    <div className="mx-auto flex h-dvh max-w-[30rem] flex-col bg-paper sm:border-x sm:border-line">
      <header className="flex h-14 shrink-0 items-center gap-2 px-2 pt-[env(safe-area-inset-top)]">
        <button
          type="button"
          aria-label="Back"
          onClick={() => navigate("/app/start")}
          className="grid size-10 place-items-center rounded-full text-ink-2 hover:bg-raised hover:text-ink"
        >
          <ChevronLeft className="size-5" strokeWidth={2} />
        </button>
        <LogoMark className="mx-auto size-[1.375rem] text-ink" />
        <span className="num w-10 text-right text-[0.8125rem] text-ink-3">2 of 3</span>
      </header>

      <main className="min-h-0 flex-1 overflow-y-auto px-5 [scrollbar-width:none] [&::-webkit-scrollbar]:hidden">
        <h1 className="mt-4 text-[1.5rem] leading-tight font-semibold tracking-[-0.02em] text-ink">Where does your day go?</h1>
        <p className="mt-2 text-[0.9375rem] text-ink-2">
          Travel times let us check a plan really works, not just that the hours are free.
        </p>

        <OnboardingState status={state.status} error={state.errors.load} retry={state.retry} />
        <FieldError message={state.errors.place} />
        <ul className="mt-7 divide-y divide-line border-y border-line">
          {(state.data?.places ?? []).map((p) => (
            <li key={p.id}>
              <button
                type="button"
                onClick={() => setSheet(p)}
                className="flex w-full items-center gap-3 py-3.5 text-left active:bg-pane"
              >
                <span className="min-w-0 flex-1">
                  <span className="block text-[0.9375rem] font-medium text-ink">{p.name}</span>
                  <span className={cn("block text-[0.8125rem]", state.data?.checklist.places_without_travel.some((place) => place.id === p.id) ? "text-ink-2" : "text-ink-3")}>{state.data?.checklist.places_without_travel.some((place) => place.id === p.id) ? "Add travel times" : "Travel times added"}</span>
                </span>
                <ChevronLeft className="size-4 rotate-180 text-ink-3" strokeWidth={2} />
              </button>
            </li>
          ))}
        </ul>

        <p className="mt-6 text-[0.8125rem] text-ink-2">Add more</p>
        <div className="mt-2 flex flex-wrap gap-2">
          {(state.data?.suggestions ?? []).map(({ name, owner_id }) => (
            <button
              key={name}
              type="button"
              disabled={state.pending.place}
              onClick={() => void state.addPlace(name, owner_id)}
              className="flex h-9 items-center gap-1.5 rounded-full border border-dashed border-line-strong pr-3.5 pl-3 text-[0.875rem] text-ink-2 transition-colors hover:text-ink active:bg-raised"
            >
              <Plus className="size-3.5" strokeWidth={2.25} />
              {name}
            </button>
          ))}
          <button
            type="button"
            onClick={() => setAdding(true)}
            className="flex h-9 items-center gap-1.5 rounded-full border border-dashed border-line-strong pr-3.5 pl-3 text-[0.875rem] text-ink-2 transition-colors hover:text-ink active:bg-raised"
          >
            <Plus className="size-3.5" strokeWidth={2.25} />
            Somewhere else
          </button>
        </div>
      </main>

      <footer className="shrink-0 px-5 pt-3 pb-[max(1rem,env(safe-area-inset-bottom))]">
        <Button onClick={() => navigate("/app/invites")} className="h-11 w-full rounded-full text-[0.9375rem] active:opacity-85">Continue</Button>
        {!!state.data?.checklist.places_without_travel.length && <p className="mt-2.5 text-center text-[0.8125rem] text-ink-3">{state.data.checklist.places_without_travel.length} places have no travel times yet. You can add them later.</p>}
      </footer>

      {sheet && <TravelSheet place={sheet} state={state} onClose={() => setSheet(null)} />}
      {adding && <AddPlace state={state} onClose={() => setAdding(false)} />}
    </div>
  );
}
