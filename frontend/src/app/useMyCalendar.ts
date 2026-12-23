import { useCallback } from "react";
import api, { type Api } from "./api";
import { loadFamily, type Member } from "./LaptopShell";
import { type Checklist, type Place, type PlacesData } from "./onboarding";
import { invalidate, load as cachedLoad, register } from "./screenCache";
import type { OwnCommitment } from "./useCalendar";
import { useOnboarding } from "./useOnboarding";
import { ago, type CalendarLink } from "./useSettings";

export type MyCalendarData = {
  link: CalendarLink;
  commitments: OwnCommitment[];
  placesWithoutTravel: { id: string; name: string }[];
  places: Place[];
  people: Member[];
  day: string;
  timezone?: string | null;
};
export type PlanEdit = { title: string; day: string; from: string; to: string; visibility: "shared" | "busy_only" };
export type WeekDay = { key: string; label: string; today: boolean; plans: OwnCommitment[] };

const WEEKDAYS = ["Sun", "Mon", "Tue", "Wed", "Thu", "Fri", "Sat"];
const MONTHS = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"];

/** The household day plus `offset` days, as a YYYY-MM-DD string. Pure calendar arithmetic, no time zone. */
export function addDays(day: string, offset: number): string {
  const [year, month, date] = day.split("-").map(Number);
  return new Date(Date.UTC(year, month - 1, date + offset)).toISOString().slice(0, 10);
}
function parts(day: string) {
  const at = new Date(`${day}T12:00:00Z`);
  return { weekday: WEEKDAYS[at.getUTCDay()], date: at.getUTCDate(), month: MONTHS[at.getUTCMonth()] };
}
const dayText = (day: string) => { const p = parts(day); return `${p.weekday} ${p.date} ${p.month}`; };

/** "Sun 20 to Tue 22 Dec", or with both months when the run crosses a month. */
function runText(first: string, last: string): string {
  const a = parts(first);
  const b = parts(last);
  return a.month === b.month ? `${a.weekday} ${a.date} to ${b.weekday} ${b.date} ${b.month}` : `${dayText(first)} to ${dayText(last)}`;
}

/** "16 to 22 Dec" for the week header. */
export function weekRange(today: string, days = 7): string {
  const a = parts(today);
  const b = parts(addDays(today, days - 1));
  return a.month === b.month ? `${a.date} to ${b.date} ${b.month}` : `${a.date} ${a.month} to ${b.date} ${b.month}`;
}

/**
 * The next `days` days from the household day: a day with plans is its own group,
 * an empty day is a group with no plans, and consecutive empty days merge into one.
 * Days come from the YYYY-MM-DD prefix of each start, so the viewer's time zone cannot move a plan.
 */
export function groupWeek(commitments: OwnCommitment[], today: string, days = 7): WeekDay[] {
  const keys = Array.from({ length: days }, (_, n) => addDays(today, n));
  const groups: WeekDay[] = [];
  let run: string[] = [];
  const flush = () => {
    if (!run.length) return;
    groups.push({ key: run[0], label: run.length === 1 ? dayText(run[0]) : runText(run[0], run[run.length - 1]), today: false, plans: [] });
    run = [];
  };
  for (const key of keys) {
    const plans = commitments.filter((c) => c.start.slice(0, 10) === key).sort((a, b) => a.start.localeCompare(b.start));
    const isToday = key === today;
    if (plans.length || isToday) {
      flush();
      groups.push({ key, label: isToday ? `Today, ${dayText(key)}` : dayText(key), today: isToday, plans });
    } else run.push(key);
  }
  flush();
  return groups;
}

export async function loadMyCalendar(client: Api): Promise<MyCalendarData> {
  const [link, own, checklist, places, ledger, family] = await Promise.all([
    client.get<CalendarLink>("/me/calendar-link"),
    client.get<{ commitments: OwnCommitment[] }>("/me/commitments"),
    client.get<Checklist>("/household/checklist"),
    client.get<PlacesData>("/household/places"),
    client.get<{ day: string }>("/ledger"),
    cachedLoad(client, "family", loadFamily),
  ]);
  return { link, commitments: own.commitments, placesWithoutTravel: checklist.places_without_travel, places: places.places, people: family.people, day: ledger.day, timezone: family.me.timezone };
}
register("my-calendar", loadMyCalendar as (client: Api) => Promise<unknown>);

/** The line under a plan: who it is for, where, or why the title is hidden. */
export function planHint(plan: OwnCommitment, data: MyCalendarData): string {
  if (plan.visibility === "busy_only") return "Only you see the title. Family sees Busy";
  const name = data.people.find((p) => p.id === plan.for_person_id)?.name;
  const who = name ? `For ${name}` : plan.source === "manual" ? "Added by you" : "From your link";
  const place = data.places.find((p) => p.id === plan.place_id)?.name;
  return place ? `${who}, ${place}` : who;
}

/** What the link row says and offers, from the link and the last sync attempt. */
export function linkRow(link: CalendarLink, syncing: boolean, syncError?: string) {
  if (!link.connected) return { hint: "Not linked. Only plans you add here count.", action: "Link" };
  const failure = syncError || link.last_error;
  const synced = link.last_synced_at ? `${link.host ?? "Calendar link"}, synced ${ago(link.last_synced_at)}` : link.host ?? "Linked";
  return {
    hint: failure ? `Last sync failed: ${failure}${link.last_synced_at ? `. Synced ${ago(link.last_synced_at)}.` : ""}` : synced,
    action: syncing ? "Syncing..." : failure ? "Try again" : "Sync now",
  };
}

/** Everything the "Your calendar" page shows, plus sync, edit, remove and disconnect. */
export function useMyCalendar(client: Api = api) {
  const load = useCallback(() => loadMyCalendar(client), [client]);
  const state = useOnboarding(load, { key: "my-calendar", client });
  const refresh = async () => { invalidate(client, "my-calendar"); invalidate(client, "settings"); await state.retry(); };
  const sync = () => state.action("sync", async () => { await client.post("/me/calendar-link/sync", {}); await refresh(); return true; });
  const save = (id: string, edit: PlanEdit) => state.action("save", async () => {
    await client.put(`/me/commitments/${encodeURIComponent(id)}`, { title: edit.title.trim(), start: `${edit.day}T${edit.from}:00`, end: `${edit.to < edit.from ? addDays(edit.day, 1) : edit.day}T${edit.to}:00`, visibility: edit.visibility });
    await refresh(); return true;
  });
  const remove = (id: string) => state.action("remove", async () => { await client.remove(`/me/commitments/${encodeURIComponent(id)}`); await refresh(); return true; });
  const disconnect = () => state.action("disconnect", async () => { await client.remove("/me/calendar-link"); await refresh(); return true; });
  return { ...state, sync, save, remove, disconnect };
}
