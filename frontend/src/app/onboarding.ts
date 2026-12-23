import api, { type Api, type Session } from "./api";
import { navigate } from "./navigation";

export type Route = `/app${string}`;
export type Person = { person_id: string; name: string; has_agent: boolean; is_dependent: boolean; joined: boolean | null; has_calendar: boolean; builder_confirmed: boolean; role?: string; can_drive?: boolean };
export type Checklist = { people: Person[]; places_without_travel: { id: string; name: string }[]; places_count?: number };
export type SetupStatus = { state: string; household_name?: string | null; provider_key_notice?: string | null };
export type Place = { id: string; name: string; owner_id: string | null };
export type PlacesData = { places: Place[]; travel: { from_id: string; to_id: string; minutes: number }[] };
export type Me = { timezone?: string | null; person_id: string; name: string; admin: boolean; can_drive?: boolean; role?: string };

export function nextStep(session: Session, status: SetupStatus, checklist: Checklist): Route {
  if (!session.token) return status.state === "empty" ? "/app/setup" : "/app/join";
  if (session.admin && (checklist.places_count === 0 || checklist.people.length < 2)) return "/app/start";
  if (session.admin && !session.places_visited && checklist.places_without_travel.length) return "/app/places";
  if (session.admin && !session.invites_visited && checklist.people.some((p) => p.has_agent && p.person_id !== session.person_id && p.joined === false)) return "/app/invites";
  const own = checklist.people.find((p) => p.person_id === session.person_id);
  if (!own?.has_calendar && !session.calendar_skipped) return "/app/calendar";
  if (own?.has_calendar && !own.builder_confirmed && !session.understood_seen) return "/app/understood";
  if (!session.notes_seen) return "/app/notes";
  return "/app";
}

const memoryFlags = new Set<string>();
export function seen(key: "invites_visited" | "notes_seen" | "calendar_skipped" | "places_visited" | "understood_seen", value?: boolean): boolean {
  // Per member, so another person on this device still gets their own steps.
  const storageKey = `wegotchu.${key}.${api.session().person_id}`;
  if (value) memoryFlags.add(storageKey);
  try {
    if (value) window.localStorage.setItem(storageKey, "true");
    return memoryFlags.has(storageKey) || window.localStorage.getItem(storageKey) === "true";
  } catch { return memoryFlags.has(storageKey); }
}

export async function chooseNext(client: Api = api): Promise<Route> {
  const status = await client.get<SetupStatus>("/setup/status");
  let session = client.session();
  if (!session.token) return nextStep(session, status, { people: [], places_without_travel: [] });
  if (!session.person_id) {
    const me = await client.get<Me>("/me");
    client.acceptSession({ token: client.token()!, person_id: me.person_id, admin: me.admin });
    session = client.session();
  }
  const [checklist, places] = await Promise.all([client.get<Checklist>("/household/checklist"), client.get<PlacesData>("/household/places")]);
  return nextStep({ ...session, invites_visited: seen("invites_visited"), notes_seen: seen("notes_seen"), calendar_skipped: seen("calendar_skipped"), places_visited: seen("places_visited"), understood_seen: seen("understood_seen") }, status, { ...checklist, places_count: places.places.length });
}

export async function moveNext(client: Api = api) { navigate(await chooseNext(client)); }

const SETUP_KEY = "wegotchu.setup";
let setupCode = "";
let setupError = "";
export function setupDraft(code?: string, error?: string) {
  // The code alone outlives a reload, in this tab only.
  try {
    if (code === undefined) setupCode ||= window.sessionStorage.getItem(SETUP_KEY) ?? "";
    else if (code) window.sessionStorage.setItem(SETUP_KEY, code);
    else window.sessionStorage.removeItem(SETUP_KEY);
  } catch { /* Blocked storage keeps the code in memory. */ }
  if (code !== undefined) setupCode = code;
  if (error !== undefined) setupError = error;
  return { code: setupCode, error: setupError };
}

export function extractSetup(value: string) {
  const trimmed = value.trim();
  try { return new URL(trimmed).hash ? new URLSearchParams(new URL(trimmed).hash.slice(1)).get("setup") ?? "" : trimmed; }
  catch { return trimmed; }
}

export const placeCount = (count: number) => `${count} ${count === 1 ? "place" : "places"}`;
export const noTravelTimes = (count: number) => `${placeCount(count)} ${count === 1 ? "has" : "have"} no travel times yet`;
