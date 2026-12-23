import { useState, type ReactNode } from "react";
import { ChevronLeft, ChevronRight, Link2, MapPin, Plus, X } from "lucide-react";
import { Button } from "@/components/ui/button";
import { Skeleton } from "@/components/ui/skeleton";
import { LogoMark } from "../landing/Logo";
import api, { type Api } from "./api";
import { LaptopShell } from "./LaptopShell";
import { go, navigate } from "./navigation";
import { FieldError } from "./OnboardingState";
import { FamilyTime } from "./familyTime";
import { clock } from "./runModel";
import { Sheet } from "./Sheet";
import type { OwnCommitment } from "./useCalendar";
import { addDays, groupWeek, linkRow, planHint, useMyCalendar, weekRange, type MyCalendarData, type PlanEdit } from "./useMyCalendar";

type View = ReturnType<typeof useMyCalendar>;
type Open = { kind: "edit" | "remove"; plan: OwnCommitment } | { kind: "disconnect" } | null;

const WEEK_NOTE = "Plans from your link change in your calendar app. Tap one you added to change it.";
const DISCONNECT_NOTE = "wegotchu stops checking the link. Plans it already brought in stay as they are.";
const WEEKDAYS = ["Sun", "Mon", "Tue", "Wed", "Thu", "Fri", "Sat"];
const FIELD = "mt-1.5 h-control w-full rounded-xl border border-line-strong bg-paper px-3 text-field text-ink [color-scheme:dark]";

function Times({ plan }: { plan: OwnCommitment }) {
  return (
    <span className="num w-10 shrink-0 text-caption leading-snug">
      <span className="sr-only">{clock(plan.start)} to {clock(plan.end)}</span>
      <span aria-hidden className="block text-ink-2">{clock(plan.start)}</span>
      <span aria-hidden className="block text-ink-3">{clock(plan.end)}</span>
    </span>
  );
}

function PlanRow({ plan, data, onEdit }: { plan: OwnCommitment; data: MyCalendarData; onEdit: () => void }) {
  const body = (
    <>
      <Times plan={plan} />
      <span className="min-w-0 flex-1">
        <span className="block truncate text-body text-ink">{plan.title}</span>
        <span className="block truncate text-caption text-ink-3">{planHint(plan, data)}</span>
      </span>
    </>
  );
  return (
    <li>
      {plan.source === "manual" ? (
        <button type="button" onClick={onEdit} className="flex min-h-14 w-full items-center gap-3 px-4 py-2.5 text-left hover:bg-raised/60 active:bg-raised">
          {body}
          <ChevronRight className="size-4 shrink-0 text-ink-3" strokeWidth={2} />
        </button>
      ) : (
        <div className="flex min-h-14 items-center gap-3 px-4 py-2.5">{body}</div>
      )}
    </li>
  );
}

function Week({ data, onEdit }: { data: MyCalendarData; onEdit: (plan: OwnCommitment) => void }) {
  return (
    <div className="mt-1">
      {groupWeek(data.commitments, data.day).map((day) => day.plans.length ? (
        <div key={day.key} className="mt-3">
          <h3 className={`px-1 text-caption ${day.today ? "font-medium text-ink" : "text-ink-2"}`}>{day.label}</h3>
          <ul className="mt-1.5 divide-y divide-line overflow-hidden rounded-2xl border border-line bg-pane">
            {day.plans.map((plan) => <PlanRow key={plan.id} plan={plan} data={data} onEdit={() => onEdit(plan)} />)}
          </ul>
        </div>
      ) : (
        <p key={day.key} className="mt-3 flex px-1 text-caption text-ink-3">
          <span className="text-ink-2">{day.label}</span>
          <span className="ml-auto">Nothing planned</span>
        </p>
      ))}
    </div>
  );
}

function WeekBlock({ data, onEdit }: { data: MyCalendarData; onEdit: (plan: OwnCommitment) => void }) {
  if (!data.link.connected && !data.commitments.length) {
    return <p className="mt-2 rounded-2xl border border-line px-4 py-4 text-body text-ink-2">Nothing planned this week. Link your calendar, or add the plans your family counts on.</p>;
  }
  return <Week data={data} onEdit={onEdit} />;
}

function weekCount(data: MyCalendarData) {
  const last = addDays(data.day, 6);
  const n = data.commitments.filter((c) => c.start.slice(0, 10) >= data.day && c.start.slice(0, 10) <= last).length;
  return `${weekRange(data.day)}, ${n} ${n === 1 ? "plan" : "plans"}`;
}

function placesNotice(data: MyCalendarData) {
  const list = data.placesWithoutTravel;
  if (!list.length) return null;
  return { label: `${list.length} ${list.length === 1 ? "place" : "places"} with no travel time`, hint: `${list.map((p) => p.name).join(", ")}. Fixes can't plan the drive yet.` };
}

/** The page before its data arrives: the link row and three days of two plans. */
function PageSkeleton({ className }: { className?: string }) {
  return (
    <div role="status" aria-busy="true" aria-label="Loading your calendar" className={className}>
      <Skeleton className="h-14 rounded-2xl" />
      {[0, 1, 2].map((group) => (
        <div key={group} className="mt-6">
          <Skeleton className="h-4 w-32" />
          <div className="mt-2 space-y-px overflow-hidden rounded-2xl border border-line">
            {[0, 1].map((row) => <Skeleton key={row} className="h-14 rounded-none" />)}
          </div>
        </div>
      ))}
    </div>
  );
}

function SheetHeader({ title, about, onClose }: { title: string; about?: string; onClose: () => void }) {
  return (
    <>
      <span aria-hidden className="mx-auto block h-1 w-9 rounded-full bg-line-strong" />
      <header className="mt-4 flex items-start">
        <div>
          <h2 className="text-title font-semibold tracking-[-0.01em] text-ink">{title}</h2>
          {about && <p className="mt-0.5 text-caption text-ink-3">{about}</p>}
        </div>
        <button type="button" onClick={onClose} aria-label="Close" className="-mt-1 ml-auto grid size-9 place-items-center rounded-full text-ink-3 hover:bg-raised hover:text-ink">
          <X className="size-[1.125rem]" strokeWidth={2} />
        </button>
      </header>
    </>
  );
}

function EditSheet({ plan, data, view, onRemove, onClose }: { plan: OwnCommitment; data: MyCalendarData; view: View; onRemove: () => void; onClose: () => void }) {
  const [draft, setDraft] = useState<PlanEdit>({ title: plan.title, day: plan.start.slice(0, 10), from: clock(plan.start), to: clock(plan.end), visibility: plan.visibility ?? "shared" });
  const valid = draft.title.trim().length > 0 && draft.title.trim().length <= 80 && Boolean(draft.from) && Boolean(draft.to) && draft.to !== draft.from;
  const set = (change: Partial<PlanEdit>) => setDraft((old) => ({ ...old, ...change }));
  const submit = async () => { if (await view.save(plan.id, draft)) onClose(); };
  return (
    <Sheet title="Change this plan" onClose={onClose}>
      <SheetHeader title="Change this plan" about="Added by you. Your family counts on it." onClose={onClose} />
      <label className="mt-4 block text-caption text-ink-2" htmlFor="plan-what">What</label>
      <input id="plan-what" value={draft.title} maxLength={80} onChange={(event) => set({ title: event.target.value })} className={`${FIELD} px-3.5`} />
      <fieldset className="mt-4">
        <legend className="text-caption text-ink-2">Day</legend>
        <div className="mt-1.5 grid grid-cols-7 gap-1.5">
          {Array.from({ length: 7 }, (_, n) => addDays(data.day, n)).map((day) => {
            const on = draft.day === day;
            return (
              <button key={day} type="button" aria-label={`${WEEKDAYS[new Date(`${day}T12:00:00Z`).getUTCDay()]} ${Number(day.slice(8))}`} aria-pressed={on} onClick={() => set({ day })} className={`grid h-12 place-items-center rounded-xl border text-center leading-tight ${on ? "border-ink bg-raised text-ink" : "border-line-strong text-ink-2 hover:text-ink"}`}>
                <span className="text-caption">{WEEKDAYS[new Date(`${day}T12:00:00Z`).getUTCDay()]}</span>
                <span className="num text-body">{Number(day.slice(8))}</span>
              </button>
            );
          })}
        </div>
      </fieldset>
      <div className="mt-4 grid grid-cols-2 gap-2">
        <div>
          <label className="block text-caption text-ink-2" htmlFor="plan-from">From</label>
          <input id="plan-from" type="time" value={draft.from} onChange={(event) => set({ from: event.target.value })} className={`num ${FIELD}`} />
        </div>
        <div>
          <label className="block text-caption text-ink-2" htmlFor="plan-to">To</label>
          <input id="plan-to" type="time" value={draft.to} onChange={(event) => set({ to: event.target.value })} className={`num ${FIELD}`} />
        </div>
      </div>
      {draft.from && draft.to && draft.to < draft.from && <p className="mt-1.5 text-caption text-ink-3">Ends the next day</p>}
      <p className="mt-4 text-caption text-ink-3">Saving changes it for everyone. A fix still waiting on it will need to be worked out again.</p>
      <FieldError message={view.errors.save} />
      <Button disabled={!valid || view.pending.save} onClick={() => void submit()} className="mt-3 h-control w-full rounded-full text-body">{view.pending.save ? "Saving..." : "Save"}</Button>
      <Button variant="ghost" onClick={onRemove} className="mt-1 h-control w-full rounded-full text-body text-ink-2 hover:text-ink">Remove this plan</Button>
    </Sheet>
  );
}

function Confirm({ title, body, yes, no, busy, error, onYes, onNo }: { title: string; body: string; yes: string; no: string; busy?: boolean; error?: string; onYes: () => void; onNo: () => void }) {
  return (
    <Sheet title={title} onClose={onNo}>
      <SheetHeader title={title} onClose={onNo} />
      <p className="mt-2 text-body text-ink-2">{body}</p>
      <FieldError message={error} />
      <Button disabled={busy} onClick={onYes} className="mt-5 h-control w-full rounded-full text-body">{yes}</Button>
      <Button variant="ghost" onClick={onNo} className="mt-1 h-control w-full rounded-full text-body text-ink-2 hover:text-ink">{no}</Button>
    </Sheet>
  );
}

function Sheets({ open, setOpen, view, data }: { open: Open; setOpen: (open: Open) => void; view: View; data: MyCalendarData }) {
  const close = () => setOpen(null);
  if (!open) return null;
  if (open.kind === "edit") return <EditSheet plan={open.plan} data={data} view={view} onRemove={() => setOpen({ kind: "remove", plan: open.plan })} onClose={close} />;
  if (open.kind === "remove") {
    const plan = open.plan;
    return <Confirm title={`Remove ${plan.title}?`} body="It comes off your calendar and the family's. A fix still waiting on it will need to be worked out again." yes="Remove plan" no="Keep it" busy={view.pending.remove} error={view.errors.remove} onYes={() => void view.remove(plan.id).then((done) => { if (done) close(); })} onNo={close} />;
  }
  return <Confirm title="Disconnect your calendar link?" body={DISCONNECT_NOTE} yes="Disconnect" no="Keep it linked" busy={view.pending.disconnect} error={view.errors.disconnect} onYes={() => void view.disconnect().then((done) => { if (done) close(); })} onNo={close} />;
}

function useLinkAction(view: View) {
  const link = view.data?.link;
  const row = link ? linkRow(link, Boolean(view.pending.sync), view.errors.sync) : null;
  const act = () => link?.connected ? void view.sync() : navigate("/app/calendar?from=my-calendar");
  return { row, act };
}

/** Phone: Settings-style groups, the week, and an Add a plan button. */
export function MyCalendar({ client = api }: { client?: Api }) {
  const view = useMyCalendar(client);
  const data = view.data;
  const [open, setOpen] = useState<Open>(null);
  const { row, act } = useLinkAction(view);
  const notice = data && placesNotice(data);
  return (
    <div className="relative mx-auto flex h-dvh w-full max-w-[30rem] flex-col bg-paper sm:border-x sm:border-line">
      <header className="flex h-14 shrink-0 items-center gap-2 px-2 pt-[env(safe-area-inset-top)]">
        <button type="button" aria-label="Back to Settings" onClick={() => navigate("/app/settings")} className="grid size-10 place-items-center rounded-full text-ink-2 hover:bg-raised hover:text-ink">
          <ChevronLeft className="size-5" strokeWidth={2} />
        </button>
        <h1 className="mx-auto text-body font-semibold tracking-[-0.01em] text-ink">Your calendar</h1>
        <LogoMark className="mr-2.5 size-[1.375rem] text-ink" />
      </header>
      <main className="min-h-0 flex-1 overflow-y-auto px-4 pb-8 [scrollbar-width:none] [&::-webkit-scrollbar]:hidden">
        {view.status === "loading" && !data && <PageSkeleton className="mt-4" />}
        {view.errors.load && !data && (
          <div role="alert" className="mt-4 px-1 text-body text-ink-2">
            {view.errors.load}
            <Button variant="outline" className="mt-2 block rounded-full" onClick={() => void view.retry()}>Retry</Button>
          </div>
        )}
        {data && row && (
          <>
            <FamilyTime zone={data.timezone} className="mt-3 px-1" />
            <section className="mt-4">
              <h2 className="px-1 text-caption text-ink-3">Where your plans come from</h2>
              <ul className="mt-2 divide-y divide-line overflow-hidden rounded-2xl border border-line bg-pane">
                <li>
                  <button type="button" disabled={view.pending.sync} onClick={act} className="flex min-h-14 w-full items-center gap-3 px-4 py-3 text-left active:bg-raised disabled:cursor-default">
                    <Link2 className="size-[1.125rem] shrink-0 text-ink-2" strokeWidth={1.75} />
                    <span className="min-w-0 flex-1">
                      <span className="block text-body text-ink">Calendar link</span>
                      <span aria-live="polite" className="block text-caption text-ink-3">{row.hint}</span>
                    </span>
                    <span className={`shrink-0 text-body ${view.pending.sync ? "text-ink-3" : "text-ink"}`}>{row.action}</span>
                  </button>
                </li>
                {notice && (
                  <li>
                    <button type="button" onClick={() => navigate("/app/places?from=my-calendar")} className="flex min-h-14 w-full items-center gap-3 px-4 py-3 text-left active:bg-raised">
                      <MapPin className="size-[1.125rem] shrink-0 text-ink-2" strokeWidth={1.75} />
                      <span className="min-w-0 flex-1">
                        <span className="block text-body text-ink">{notice.label}</span>
                        <span className="block text-caption text-ink-3">{notice.hint}</span>
                      </span>
                      <span className="shrink-0 text-body text-ink">Add</span>
                    </button>
                  </li>
                )}
              </ul>
              <p className="mt-2 px-1 text-caption text-ink-3">wegotchu checks the link every hour. Your agent plans with what you see on this page.</p>
            </section>
            <section className="mt-7">
              <div className="flex items-baseline px-1">
                <h2 className="text-caption text-ink-3">This week</h2>
                <span className="num ml-auto text-caption text-ink-3">{weekCount(data)}</span>
              </div>
              {data.link.connected && <p className="mt-1 px-1 text-caption text-ink-3">{WEEK_NOTE}</p>}
              <WeekBlock data={data} onEdit={(plan) => setOpen({ kind: "edit", plan })} />
            </section>
            {data.link.connected && (
              <section className="mt-7 px-1">
                <h2 className="text-caption text-ink-3">Stop reading this link</h2>
                <p className="mt-1 text-caption text-ink-3">{DISCONNECT_NOTE}</p>
                <FieldError message={view.errors.disconnect && !open ? view.errors.disconnect : undefined} />
                <Button variant="outline" onClick={() => setOpen({ kind: "disconnect" })} className="mt-3 h-control-sm rounded-full border-line-strong px-4 text-caption text-ink-2 hover:text-ink">Disconnect calendar link</Button>
              </section>
            )}
          </>
        )}
      </main>
      {data && (
        <footer className="shrink-0 px-4 pt-2 pb-[max(1rem,env(safe-area-inset-bottom))]">
          <Button onClick={() => navigate("/app/plans?from=my-calendar")} className="h-control w-full rounded-full text-body active:opacity-85">
            <Plus className="size-4" strokeWidth={2} />
            Add a plan
          </Button>
        </footer>
      )}
      {data && <Sheets open={open} setOpen={setOpen} view={view} data={data} />}
    </div>
  );
}

function Section({ title, about, children }: { title: string; about: ReactNode; children: ReactNode }) {
  return (
    <section className="grid grid-cols-1 gap-4 border-t border-line py-8 lg:grid-cols-[15rem_minmax(0,1fr)] lg:gap-10">
      <div>
        <h2 className="text-body font-semibold tracking-[-0.01em] text-ink">{title}</h2>
        <div className="mt-1 text-caption leading-relaxed text-ink-3">{about}</div>
      </div>
      <div className="min-w-0">{children}</div>
    </section>
  );
}

function DeskRow({ icon: Icon, label, hint, action, busy, onClick }: { icon: typeof Link2; label: string; hint: string; action: string; busy?: boolean; onClick: () => void }) {
  return (
    <li className="flex min-h-14 items-center gap-3 px-4 py-3">
      <Icon className="size-[1.125rem] shrink-0 text-ink-2" strokeWidth={1.75} />
      <span className="min-w-0 flex-1">
        <span className="block text-body text-ink">{label}</span>
        <span aria-live="polite" className="block truncate text-caption text-ink-3">{hint}</span>
      </span>
      <Button variant="outline" disabled={busy} onClick={onClick} className="h-control-sm shrink-0 rounded-full border-line-strong px-3.5 text-caption text-ink-2 hover:text-ink">{action}</Button>
    </li>
  );
}

/** Laptop: the Settings sidebar shell with the same page in two-column sections. */
export function MyCalendarDesktop({ client = api }: { client?: Api }) {
  const view = useMyCalendar(client);
  const data = view.data;
  const [open, setOpen] = useState<Open>(null);
  const { row, act } = useLinkAction(view);
  const notice = data && placesNotice(data);
  return (
    <LaptopShell
      active="Settings"
      client={client}
      mainClassName="overflow-y-auto [scrollbar-width:none]"
      crumb={<><a href="/app/settings" onClick={(event) => go(event, "/app/settings")} className="text-ink-3 hover:text-ink">Settings</a><span className="text-ink-3">/</span><span className="truncate text-ink">Your calendar</span></>}
    >
      <div className="mx-auto w-full max-w-[56rem] px-8 pt-8 pb-12">
        <div className="flex items-end gap-4 pb-8">
          <div className="min-w-0 flex-1">
            <h1 className="text-heading font-semibold tracking-[-0.02em] text-ink">Your calendar</h1>
            <p className="text-body text-ink-3">Your agent plans with what you see on this page.</p>
            <FamilyTime zone={data?.timezone} />
          </div>
          {data && (
            <Button onClick={() => navigate("/app/plans?from=my-calendar")} className="h-control-sm shrink-0 rounded-full px-4 text-caption">
              <Plus className="size-4" strokeWidth={2} />
              Add a plan
            </Button>
          )}
        </div>
        {view.status === "loading" && !data && <PageSkeleton />}
        {view.errors.load && !data && (
          <div role="alert" className="text-body text-ink-2">
            {view.errors.load}
            <Button variant="outline" className="ml-3 h-control-sm text-caption rounded-full" onClick={() => void view.retry()}>Retry</Button>
          </div>
        )}
        {data && row && (
          <>
            <Section title="Where your plans come from" about="wegotchu checks the link every hour.">
              <ul className="divide-y divide-line overflow-hidden rounded-2xl border border-line bg-pane">
                <DeskRow icon={Link2} label="Calendar link" hint={row.hint} action={row.action} busy={view.pending.sync} onClick={act} />
                {notice && <DeskRow icon={MapPin} label={notice.label} hint={notice.hint} action="Add" onClick={() => navigate("/app/places?from=my-calendar")} />}
              </ul>
            </Section>
            <Section title="This week" about={<><span className="num block">{weekCount(data)}</span>{data.link.connected && <span className="mt-2 block">{WEEK_NOTE}</span>}</>}>
              <div className="-mt-3"><WeekBlock data={data} onEdit={(plan) => setOpen({ kind: "edit", plan })} /></div>
            </Section>
            {data.link.connected && (
              <Section title="Stop reading this link" about={DISCONNECT_NOTE}>
                <FieldError message={view.errors.disconnect && !open ? view.errors.disconnect : undefined} />
                <Button variant="outline" onClick={() => setOpen({ kind: "disconnect" })} className="h-control-sm rounded-full border-line-strong px-4 text-caption text-ink-2 hover:text-ink">Disconnect calendar link</Button>
              </Section>
            )}
          </>
        )}
      </div>
      {data && <Sheets open={open} setOpen={setOpen} view={view} data={data} />}
    </LaptopShell>
  );
}
