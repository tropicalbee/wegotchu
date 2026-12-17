import { ChevronLeft, Plus } from "lucide-react";
import { Button } from "@/components/ui/button";
import { cn } from "@/lib/utils";
import { LogoMark } from "../landing/Logo";
import { useState } from "react";
import api, { type Api } from "./api";
import { fromSettings, navigate } from "./navigation";
import { clock, dayLabel } from "./runModel";
import { useCalendar, type ManualSpec } from "./useCalendar";
import { OnboardingState, FieldError } from "./OnboardingState";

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
            "h-9 rounded-full border px-3.5 text-[0.875rem] transition-colors active:bg-raised",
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
      <label htmlFor={id} className="block text-[0.8125rem] text-ink-2">
        {label}
      </label>
      <input
        id={id}
        type={type}
        value={value}
        onChange={(event) => onChange(event.target.value)}
        className="num mt-1.5 h-11 w-full rounded-xl border border-line-strong bg-pane px-3.5 text-[1rem] text-ink [color-scheme:dark]"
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
  const back = () => navigate(fromSettings() ? "/app/settings" : "/app/calendar");
  const add = () => state.add({ title, start: `${state.data?.day}T${begin}`, end: `${state.data?.day}T${end}`, repeat, place_id: place || null, for_person_id: dependent || null, visibility: "shared" });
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
        <h1 className="mt-4 text-[1.5rem] leading-tight font-semibold tracking-[-0.02em] text-ink">Add your plans</h1>
        <p className="mt-2 text-[0.9375rem] text-ink-2">Only the ones others rely on: pickups, rides, appointments, work.</p>

        <OnboardingState status={state.status} error={state.errors.load} retry={state.retry} />
        <ul className="mt-6 divide-y divide-line border-y border-line">
          {(state.data?.commitments ?? []).map((p) => (
            <li key={p.id} className="py-3">
              <span className="block text-[0.9375rem] font-medium text-ink">{p.title}</span>
              <span className="num block text-[0.8125rem] text-ink-3">
                {dayLabel(p.start)}, {clock(p.start)} to {clock(p.end)}
              </span>
            </li>
          ))}
        </ul>

        <section aria-labelledby="new-plan" className="mt-6 rounded-2xl border border-line-strong bg-pane p-4">
          <h2 id="new-plan" className="flex items-center gap-2 text-[0.9375rem] font-medium text-ink">
            <Plus className="size-4 text-ink-3" strokeWidth={2.25} />
            New plan
          </h2>

          <div className="mt-4">
            <Field id="plan-title" label="What" value={title} onChange={setTitle} />
          </div>
          <div className="mt-3 flex gap-3">
            <Field id="plan-start" label="From" value={begin} type="time" onChange={setBegin} />
            <Field id="plan-end" label="To" value={end} type="time" onChange={setEnd} />
          </div>

          <p className="mt-4 text-[0.8125rem] text-ink-2">Repeats</p>
          <Chips options={[{ id: "none", label: "Once" }, { id: "weekdays", label: "Weekdays" }, { id: "weekly", label: "Every week" }]} on={repeat} onChange={(value) => setRepeat(value as ManualSpec["repeat"])} />
          <p className="mt-4 text-[0.8125rem] text-ink-2">Where</p>
          <Chips options={(state.data?.places ?? []).map((p) => ({ id: p.id, label: p.name }))} on={place} onChange={setPlace} />
          <p className="mt-4 text-[0.8125rem] text-ink-2">Who is it for?</p>
          <Chips options={[{ id: "", label: "Just me" }, ...(state.data?.checklist.people ?? []).filter((p) => p.is_dependent).map((p) => ({ id: p.person_id, label: p.name }))]} on={dependent} onChange={setDependent} />
          <p className="mt-2 text-[0.8125rem] text-ink-3">Choose who this plan supports.</p>
          <FieldError message={state.errors.plan} />

          <Button disabled={state.pending.plan || !state.data || !title.trim() || !begin || !end} onClick={() => void add()} variant="outline" className="mt-5 h-10 w-full rounded-full border-line-strong bg-transparent text-[0.9375rem] text-ink active:bg-raised">
            {state.pending.plan ? "Adding..." : "Add plan"}
          </Button>
        </section>
      </main>

      <footer className="shrink-0 px-5 pt-3 pb-[max(1rem,env(safe-area-inset-bottom))]">
        <Button onClick={back} className="h-11 w-full rounded-full text-[0.9375rem] active:opacity-85">Done</Button>
      </footer>
    </div>
  );
}
