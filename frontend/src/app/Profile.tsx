import { useState, type FormEvent } from "react";
import { ChevronLeft, ChevronRight } from "lucide-react";
import { Button } from "@/components/ui/button";
import { Skeleton } from "@/components/ui/skeleton";
import { cn } from "@/lib/utils";
import { LogoMark } from "../landing/Logo";
import api, { type Api } from "./api";
import { Face, LaptopShell, Section } from "./LaptopShell";
import { go, navigate } from "./navigation";
import { SheetTop } from "./PlanSheets";
import { Sheet } from "./Sheet";
import { useProfile } from "./useProfile";
import { day } from "./WhoCovered";

const FOCUS = "outline-none focus-visible:ring-2 focus-visible:ring-ink/70";
const FIELD = `mt-1.5 h-control w-full rounded-xl border border-line-strong bg-paper px-3.5 text-field text-ink ${FOCUS}`;
const EDIT = "h-control-sm rounded-full border-line-strong bg-transparent px-4 text-caption text-ink";
const REMEMBERS = "wegotchu remembers who stepped in, so it isn’t always the same person.";
const SHOWING_UP = "Showing up for each other";

type View = ReturnType<typeof useProfile>;
type Data = NonNullable<View["data"]>;
const whoYouAre = (data: Data) => [data.role, `in ${data.family}`].filter(Boolean).join(" ");

function DriveRow({ view, on, hint }: { view: View; on: boolean; hint?: boolean }) {
  return (
    <>
      <div className="flex min-h-14 items-center gap-3 rounded-2xl border border-line bg-pane px-4 py-3">
        <span className="min-w-0 flex-1">
          <span className="block text-body text-ink">I can drive</span>
          {hint && <span className="block text-caption text-ink-3">wegotchu only asks drivers for rides</span>}
        </span>
        <button type="button" role="switch" aria-checked={on} aria-label="I can drive" onClick={() => void view.setDrive(!on)} className={cn("relative h-7 w-12 shrink-0 rounded-full border transition-colors after:absolute after:-inset-2 after:content-['']", on ? "border-ink bg-ink" : "border-line-strong bg-raised", FOCUS)}>
          <span className={cn("absolute top-1/2 size-5 -translate-y-1/2 rounded-full transition-[left] motion-reduce:transition-none", on ? "left-[1.5rem] bg-paper" : "left-[0.2rem] bg-ink-2")} />
        </button>
      </div>
      {view.errors.drive && <p role="alert" className="mt-2 px-1 text-caption text-ink-2">{view.errors.drive}</p>}
    </>
  );
}

function Covers({ data }: { data: Data }) {
  return (
    <ul className="divide-y divide-line overflow-hidden rounded-2xl border border-line bg-pane">
      {data.covers.length === 0 && <li className="px-4 py-3 text-body text-ink-2">No covers yet. When someone steps in, it shows up here.</li>}
      {data.covers.map((cover) => (
        <li key={cover.key} className="flex items-center gap-3 px-4 py-3">
          <Face name={cover.who} className="size-9" />
          <span className="min-w-0 flex-1">
            <span className="block text-body text-ink">{cover.line}</span>
            {cover.reason && <span className="block truncate text-caption text-ink-3">{cover.reason}</span>}
          </span>
          <span className="num shrink-0 text-caption text-ink-3">{day(cover.date)}</span>
        </li>
      ))}
      <li>
        <a href="/app/covered" onClick={(event) => go(event, "/app/covered")} className={cn("flex min-h-12 items-center gap-3 px-4 py-3 text-body text-ink-2 hover:bg-raised/60 hover:text-ink", FOCUS)}>
          Everyone’s covers
          <ChevronRight aria-hidden className="ml-auto size-4 text-ink-3" strokeWidth={2} />
        </a>
      </li>
    </ul>
  );
}

function EditSheet({ view, data, onClose }: { view: View; data: Data; onClose: () => void }) {
  const [name, setName] = useState(data.name);
  const [role, setRole] = useState(data.role ?? "");
  // An error from an earlier visit to the sheet is not this one's.
  const [sent, setSent] = useState(false);
  const submit = async (event: FormEvent) => {
    event.preventDefault();
    setSent(true);
    if (await view.save({ name, role })) onClose();
  };
  return (
    <Sheet title="About you" onClose={onClose}>
      <SheetTop title="About you" onClose={onClose} />
      <form onSubmit={(event) => void submit(event)}>
        <label htmlFor="profile-name" className="mt-3 block text-caption text-ink-2">What does your family call you?</label>
        <input id="profile-name" value={name} onChange={(event) => setName(event.target.value)} maxLength={40} className={FIELD} />
        <label htmlFor="profile-role" className="mt-4 block text-caption text-ink-2">Who are you to them?</label>
        <input id="profile-role" value={role} onChange={(event) => setRole(event.target.value)} maxLength={40} className={FIELD} />
        {sent && view.errors.save && <p role="alert" className="mt-3 text-caption text-ink-2">{view.errors.save}</p>}
        <Button type="submit" disabled={view.pending.save} className="mt-5 h-control w-full rounded-full text-body">{view.pending.save ? "Saving..." : "Save"}</Button>
      </form>
    </Sheet>
  );
}

/** Skeletons in the page's shape, or the usual Retry. */
function Waiting({ view }: { view: View }) {
  if (view.errors.load) {
    return (
      <div role="alert" className="mt-4 px-1 text-body text-ink-2">
        {view.errors.load}
        <Button variant="outline" className="mt-2 block rounded-full" onClick={() => void view.retry()}>Retry</Button>
      </div>
    );
  }
  return (
    <div role="status" aria-busy="true" aria-label="Loading your page" className="mt-5 flex flex-col items-center gap-3">
      <Skeleton className="size-20 rounded-full" />
      <Skeleton className="h-7 w-32" />
      <Skeleton className="mt-6 h-16 w-full rounded-2xl" />
      <Skeleton className="h-40 w-full rounded-2xl" />
    </div>
  );
}

export function Profile({ client = api }: { client?: Api }) {
  const view = useProfile(client);
  const [open, setOpen] = useState(false);
  const data = view.data;
  return (
    <div className="mx-auto flex h-dvh max-w-[30rem] flex-col bg-paper sm:border-x sm:border-line">
      <header className="flex h-14 shrink-0 items-center gap-2 px-2 pt-[env(safe-area-inset-top)]">
        <button type="button" aria-label="Back to Settings" onClick={() => navigate("/app/settings")} className={cn("grid size-10 place-items-center rounded-full text-ink-2 hover:bg-raised hover:text-ink", FOCUS)}>
          <ChevronLeft className="size-5" strokeWidth={2} />
        </button>
        <p className="mx-auto text-body font-semibold tracking-[-0.01em] text-ink">You</p>
        <LogoMark className="mr-2.5 size-[1.375rem] text-ink" />
      </header>
      <main className="min-h-0 flex-1 overflow-y-auto px-4 pb-8 [scrollbar-width:none]">
        {!data ? <Waiting view={view} /> : (
          <>
            <div className="mt-5 flex flex-col items-center text-center">
              <Face name={data.name} className="size-20 [&>*]:text-heading" />
              <h1 className="mt-3 text-heading leading-tight font-semibold tracking-[-0.02em] text-ink">{data.name}</h1>
              <p className="mt-0.5 text-body text-ink-2">{whoYouAre(data)}</p>
              <Button variant="outline" onClick={() => setOpen(true)} className={`mt-3 ${EDIT}`}>Edit</Button>
            </div>
            <section className="mt-8"><DriveRow view={view} on={data.canDrive} hint /></section>
            <section className="mt-8">
              <h2 className="mb-2 px-1 text-caption text-ink-3">{SHOWING_UP}</h2>
              <Covers data={data} />
              <p className="mt-2 px-1 text-caption text-ink-3">{REMEMBERS}</p>
            </section>
          </>
        )}
      </main>
      {open && data && <EditSheet view={view} data={data} onClose={() => setOpen(false)} />}
    </div>
  );
}

export function ProfileDesktop({ client = api }: { client?: Api }) {
  const view = useProfile(client);
  const [open, setOpen] = useState(false);
  const data = view.data;
  const crumb = (
    <>
      <a href="/app/settings" onClick={(event) => go(event, "/app/settings")} className="text-ink-3 hover:text-ink">Settings</a>
      <span className="text-ink-3">/</span>
      <span className="text-ink">You</span>
    </>
  );
  return (
    <LaptopShell active="Settings" client={client} mainClassName="overflow-y-auto [scrollbar-width:none]" crumb={crumb}>
      <div className="mx-auto w-full max-w-[56rem] px-8 pt-8 pb-12">
        {!data ? <Waiting view={view} /> : (
          <>
            <div className="flex items-center gap-4 pb-8">
              <Face name={data.name} className="size-14 [&>*]:text-heading" />
              <div className="min-w-0 flex-1">
                <h1 className="text-heading font-semibold tracking-[-0.02em] text-ink">{data.name}</h1>
                <p className="text-body text-ink-3">{whoYouAre(data)}</p>
              </div>
              <Button variant="outline" onClick={() => setOpen(true)} className={EDIT}>Edit</Button>
            </div>
            <Section title="Rides" about="wegotchu only asks drivers for rides."><DriveRow view={view} on={data.canDrive} /></Section>
            <Section title={SHOWING_UP} about={REMEMBERS}><Covers data={data} /></Section>
          </>
        )}
      </div>
      {open && data && <EditSheet view={view} data={data} onClose={() => setOpen(false)} />}
    </LaptopShell>
  );
}
