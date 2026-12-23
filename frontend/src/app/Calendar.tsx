import { useRef, useState } from "react";
import { CalendarArrowUp, CalendarPlus, ChevronDown, ChevronLeft, Link2 } from "lucide-react";
import { Button } from "@/components/ui/button";
import { cn } from "@/lib/utils";
import { LogoMark } from "../landing/Logo";
import api, { type Api } from "./api";
import { keepOrigin, navigate, returnTo } from "./navigation";
import { useCalendar } from "./useCalendar";
import { OnboardingState, FieldError } from "./OnboardingState";

// Design state: Ellie on her phone right after joining, pasting her iPhone calendar link.

const HELP = [
  {
    app: "iPhone (iCloud)",
    steps: "Open Calendar, tap Calendars, tap the i next to yours, turn on Public Calendar, then Share Link and Copy.",
  },
  {
    app: "Google Calendar",
    steps: "In a browser, open Google Calendar settings, pick your calendar, and copy the Secret address in iCal format.",
  },
  { app: "Outlook", steps: "In Outlook on the web, open Settings, Calendar, Shared calendars, publish it, and copy the ICS link." },
];

function Help() {
  const [open, setOpen] = useState<string | null>("iPhone (iCloud)");
  return (
    <ul className="divide-y divide-line border-y border-line">
      {HELP.map(({ app, steps }) => {
        const isOpen = open === app;
        return (
          <li key={app}>
            <button
              type="button"
              aria-expanded={isOpen}
              onClick={() => setOpen(isOpen ? null : app)}
              className="flex h-12 w-full items-center text-left text-body text-ink active:bg-pane"
            >
              {app}
              <ChevronDown
                className={cn("ml-auto size-4 text-ink-3 transition-transform motion-reduce:transition-none", isOpen && "rotate-180")}
                strokeWidth={2}
              />
            </button>
            {isOpen && <p className="pb-3.5 text-body text-ink-2">{steps}</p>}
          </li>
        );
      })}
    </ul>
  );
}

function Other({ icon: Icon, label, hint, onClick }: { icon: typeof Link2; label: string; hint: string; onClick: () => void }) {
  return (
    <button type="button" onClick={onClick} className="flex w-full items-center gap-3 py-3 text-left active:bg-pane">
      <span className="grid size-10 shrink-0 place-items-center rounded-full border border-line-strong">
        <Icon className="size-[1.125rem] text-ink-2" strokeWidth={1.75} />
      </span>
      <span className="min-w-0">
        <span className="block text-body text-ink">{label}</span>
        <span className="block text-caption text-ink-3">{hint}</span>
      </span>
    </button>
  );
}

export function Calendar({ client = api }: { client?: Api }) {
  const state = useCalendar(client);
  const [url, setUrl] = useState("");
  const file = useRef<HTMLInputElement>(null);
  const origin = returnTo();
  const found = state.summary;
  const unknown = found?.unknown_locations.length ?? 0;
  const result = found && <p role="status" className="mt-1.5 text-caption text-ink-3">{found.imported + found.updated + found.removed === 0 ? "Nothing new. These plans are already here." : <>Added {found.imported + found.updated} {found.imported + found.updated === 1 ? "plan" : "plans"}{unknown ? `. ${unknown} ${unknown === 1 ? "place" : "places"} we don’t know yet` : ""}</>}{found.all_day ? `${found.imported + found.updated + found.removed === 0 ? " " : ". "}${found.all_day === 1 ? "1 all-day event was" : `${found.all_day} all-day events were`} left out.` : ""}</p>;
  return (
    <div className="mx-auto flex h-dvh max-w-[30rem] flex-col bg-paper sm:border-x sm:border-line">
      <header className="flex h-14 shrink-0 items-center gap-2 px-2 pt-[env(safe-area-inset-top)]">
        <button
          type="button"
          aria-label="Back"
          onClick={() => navigate(origin ?? "/app/invites")}
          className="grid size-10 place-items-center rounded-full text-ink-2 hover:bg-raised hover:text-ink"
        >
          <ChevronLeft className="size-5" strokeWidth={2} />
        </button>
        <LogoMark className="mx-auto h-7 text-ink" />
        {origin ? <span className="w-10" /> : <span className="num w-10 text-right text-caption text-ink-3">1 of 3</span>}
      </header>

      <main className="min-h-0 flex-1 overflow-y-auto px-5 [scrollbar-width:none] [&::-webkit-scrollbar]:hidden">
        <h1 className="mt-4 text-heading leading-tight font-semibold tracking-[-0.02em] text-ink">Bring in your calendar</h1>
        <p className="mt-2 text-body text-ink-2">
          Your agent needs to know when you’re busy. Nothing is shared until you say so.
        </p>
        <OnboardingState status={state.status} error={state.errors.load} retry={state.retry} />

        <label htmlFor="cal-link" className="mt-7 block text-caption text-ink-2">
          Paste your calendar link
        </label>
        <div className="relative mt-1.5">
          <Link2 aria-hidden className="absolute top-1/2 left-3.5 size-4 -translate-y-1/2 text-ink-3" strokeWidth={1.75} />
          <input
            id="cal-link"
            inputMode="url"
            value={url}
            onChange={(event) => setUrl(event.target.value)}
            disabled={state.pending.link}
            className="h-control w-full truncate rounded-xl border border-line-strong bg-pane pr-3.5 pl-10 text-field text-ink"
          />
        </div>
        <FieldError message={state.errors.link} />
        {state.source !== "file" && result}
        {(state.source === "link" || !!url.trim()) && <p className="mt-1.5 text-caption text-ink-3">We check it every hour, so changes show up on their own.</p>}

        <p className="mt-6 text-caption text-ink-2">Where do I find it?</p>
        <div className="mt-2">
          <Help />
        </div>

        <p className="mt-6 text-caption text-ink-2">Or</p>
        <div className="mt-1 divide-y divide-line">
          <Other icon={CalendarPlus} label="Add plans by hand" hint="Pickups, appointments, the things others rely on" onClick={() => navigate(keepOrigin("/app/plans"))} />
          <Other icon={CalendarArrowUp} label="Choose a calendar file" hint="An .ics file from a computer, up to 1 MB" onClick={() => file.current?.click()} />
          <input ref={file} type="file" accept=".ics,text/calendar" aria-label="Calendar file" className="hidden" disabled={state.pending.file} onChange={(event) => { const selected = event.target.files?.[0]; if (selected) void state.upload(selected); event.target.value = ""; }} />
          <FieldError message={state.errors.file} />
          {state.source === "file" && result}
        </div>
      </main>

      <footer className="shrink-0 px-5 pt-3 pb-[max(1rem,env(safe-area-inset-bottom))]">
        <Button disabled={state.pending.link || state.status === "loading" || !state.summary && !url.trim()} onClick={() => state.summary ? void state.skip() : void state.connect(url)} className="h-control w-full rounded-full text-body active:opacity-85">{state.pending.link ? "Connecting..." : state.summary ? "Continue" : "Connect calendar"}</Button>
        {!origin && (
          <button type="button" disabled={state.pending.skip} onClick={() => void state.skip()} className="mt-1 h-control w-full text-body text-ink-2 hover:text-ink">
            Skip for now
          </button>
        )}
      </footer>
    </div>
  );
}
