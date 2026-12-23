import { ChevronLeft, Plus } from "lucide-react";
import { Button } from "@/components/ui/button";
import { cn } from "@/lib/utils";
import { LogoMark } from "../landing/Logo";
import { useState } from "react";
import api, { type Api } from "./api";
import { navigate, returnTo } from "./navigation";
import { clock, dayLabel } from "./runModel";
import { useCalendar, type ManualSpec } from "./useCalendar";
import { OnboardingState, FieldError } from "./OnboardingState";
import { FamilyTime } from "./familyTime";
import { addDays } from "./useMyCalendar";

// Design state: Sarah adding Sophie's school pickup by hand on her phone, one plan already added.

function Chips({ options, on, onChange }: { options: { id: string; label: string }[]; on: string; onChange: (id: string) => void }) {
  return (
    <div className="mt-2 flex flex-wrap gap-2">
      {options.map((o) => (
        <button
          key={o.id}
          type="button"
          aria-pressed={o.id === on}
          onClick={() => onChange(o.id)}
          className={cn(
            "h-control-sm rounded-full border px-3.5 text-caption transition-colors active:bg-raised",
            o.id === on ? "border-ink bg-ink text-paper" : "border-line-strong text-ink-2 hover:text-ink",
          )}
        >
          {o.label}
        </button>
      ))}
    </div>
  );
}

function Field({ id, label, value, type = "text", onChange }: { id: string; label: string; value: string; type?: string; onChange: (value: string) => void }) {
  return (
    <div className="min-w-0 flex-1">
      <label htmlFor={id} className="block text-caption text-ink-2">
        {label}
      </label>
      <input
        id={id}
        type={type}
        value={value}
        onChange={(event) => onChange(event.target.value)}
        className="num mt-1.5 h-control w-full rounded-xl border border-line-strong bg-pane px-3.5 text-field text-ink [color-scheme:dark]"
      />
    </div>
  );
}

export function AddPlans({ client = api }: { client?: Api }) {
  const state = useCalendar(client);
  const [title, setTitle] = useState("");
  const [begin, setBegin] = useState("");
  const [end, setEnd] = useState("");
  const [repeat, setRepeat] = useState<ManualSpec["repeat"]>("none");
  const [place, setPlace] = useState("");
  const [dependent, setDependent] = useState("");
  // "" is the household's today; "weekdays" means every one, so it takes no day.
  const [picked, setPicked] = useState("");
  const today = state.data?.day;
  const day = (repeat !== "weekdays" && picked) || today;
  const days = today ? Array.from({ length: 7 }, (_, n) => {
    const id = addDays(today, n);
    return { id, label: n ? `${new Date(`${id}T12:00:00Z`).toLocaleDateString("en-US", { weekday: "short", timeZone: "UTC" })} ${Number(id.slice(8))}` : "Today" };
  }) : [];
  const back = () => navigate(returnTo() ?? "/app/calendar");
  // An end before the start is the next morning.
  const overnight = Boolean(begin && end && end < begin);
  const add = () => state.add({ title, start: `${day}T${begin}`, end: `${overnight ? addDays(day!, 1) : day}T${end}`, repeat, place_id: place || null, for_person_id: dependent || null, visibility: "shared" }).then((added) => { if (added) setPicked(""); });
  return (
    <div className="mx-auto flex h-dvh max-w-[30rem] flex-col bg-paper sm:border-x sm:border-line">
      <header className="flex h-14 shrink-0 items-center gap-2 px-2 pt-[env(safe-area-inset-top)]">
        <button
          type="button"
          aria-label="Back"
          onClick={back}
          className="grid size-10 place-items-center rounded-full text-ink-2 hover:bg-raised hover:text-ink"
        >
          <ChevronLeft className="size-5" strokeWidth={2} />
        </button>
        <LogoMark className="mx-auto h-7 text-ink" />
        <span className="w-10" />
      </header>

      <main className="min-h-0 flex-1 overflow-y-auto px-5 [scrollbar-width:none] [&::-webkit-scrollbar]:hidden">
        <h1 className="mt-4 text-heading leading-tight font-semibold tracking-[-0.02em] text-ink">Add your plans</h1>
        <p className="mt-2 text-body text-ink-2">Only the ones others rely on: pickups, rides, appointments, work.</p>
        <FamilyTime zone={state.data?.me.timezone} className="mt-2" />

        <OnboardingState status={state.status} error={state.errors.load} retry={state.retry} />
        <ul className="mt-6 divide-y divide-line border-y border-line">
          {(state.data?.commitments ?? []).map((p) => (
            <li key={p.id} className="py-3">
              <span className="block text-body font-medium text-ink">{p.title}</span>
              <span className="num block text-caption text-ink-3">
                {dayLabel(p.start)}, {clock(p.start)} to {clock(p.end)}
              </span>
            </li>
          ))}
        </ul>

        <section aria-labelledby="new-plan" className="mt-6 rounded-2xl border border-line-strong bg-pane p-4">
          <h2 id="new-plan" className="flex items-center gap-2 text-body font-medium text-ink">
            <Plus className="size-4 text-ink-3" strokeWidth={2.25} />
            New plan
          </h2>

          <div className="mt-4">
            <Field id="plan-title" label="What" value={title} onChange={setTitle} />
          </div>
          {repeat !== "weekdays" && <>
            <p className="mt-4 text-caption text-ink-2">Day</p>
            <Chips options={days} on={day ?? ""} onChange={setPicked} />
            <p className="mt-2 text-caption text-ink-3">Up to a week ahead. For later plans, link your calendar.</p>
          </>}
          <div className="mt-3 flex gap-3">
            <Field id="plan-start" label="From" value={begin} type="time" onChange={setBegin} />
            <Field id="plan-end" label="To" value={end} type="time" onChange={setEnd} />
          </div>

          {overnight && <p className="mt-1.5 text-caption text-ink-3">Ends the next day</p>}

          <p className="mt-4 text-caption text-ink-2">Repeats</p>
          <Chips options={[{ id: "none", label: "Once" }, { id: "weekdays", label: "Weekdays" }, { id: "weekly", label: "Every week" }]} on={repeat} onChange={(value) => setRepeat(value as ManualSpec["repeat"])} />
          <p className="mt-4 text-caption text-ink-2">Where</p>
          <Chips options={(state.data?.places ?? []).map((p) => ({ id: p.id, label: p.name }))} on={place} onChange={setPlace} />
          <p className="mt-4 text-caption text-ink-2">Who is it for?</p>
          <Chips options={[{ id: "", label: "Just me" }, ...(state.data?.checklist.people ?? []).filter((p) => p.is_dependent).map((p) => ({ id: p.person_id, label: p.name }))]} on={dependent} onChange={setDependent} />
          <p className="mt-2 text-caption text-ink-3">Choose who this plan supports.</p>
          <FieldError message={state.errors.plan} />

          <Button disabled={state.pending.plan || !state.data || !title.trim() || !begin || !end} onClick={() => void add()} variant="outline" className="mt-5 h-control w-full rounded-full border-line-strong bg-transparent text-body text-ink active:bg-raised">
            {state.pending.plan ? "Adding..." : "Add plan"}
          </Button>
        </section>
      </main>

      <footer className="shrink-0 px-5 pt-3 pb-[max(1rem,env(safe-area-inset-bottom))]">
        <Button onClick={back} className="h-control w-full rounded-full text-body active:opacity-85">Done</Button>
      </footer>
    </div>
  );
}
