import { useCallback, useState } from "react";
import api, { ApiError, type Api } from "./api";
import { keepOrigin, navigate, returnTo } from "./navigation";
import { invalidate } from "./screenCache";
import { seen, type Checklist, type Me, type PlacesData } from "./onboarding";
import { useOnboarding } from "./useOnboarding";

export type ImportSummary = { imported: number; updated: number; removed: number; unknown_locations: string[]; all_day?: number };
export type OwnCommitment = {
  id: string; title: string; start: string; end: string; source: string;
  visibility?: "shared" | "busy_only"; place_id?: string | null; for_person_id?: string | null; requires?: string | null;
};
export type ManualSpec = { title: string; start: string; end: string; repeat: "none" | "weekdays" | "weekly"; place_id: string | null; for_person_id: string | null; visibility: "shared" | "busy_only" };
const ADDED_KEY = "plans_added";
/** Read and clear the count handed over by add(), so the note shows once and never on a later visit. */
function takeAdded(): number {
  try { const value = Number(window.sessionStorage.getItem(ADDED_KEY)); window.sessionStorage.removeItem(ADDED_KEY); return Number.isFinite(value) ? value : 0; } catch { return 0; }
}
export function useCalendar(client: Api = api) {
  const [summary, setSummary] = useState<ImportSummary | null>(() => { const added = takeAdded(); return added ? { imported: added, updated: 0, removed: 0, unknown_locations: [] } : null; });
  // Which button the result or error belongs to; a new try drops the last one.
  const [source, setSource] = useState<"link" | "file" | "added">("added");
  const load = useCallback(async () => {
    const [me, checklist, places, commitments, ledger] = await Promise.all([
      client.get<Me>("/me"), client.get<Checklist>("/household/checklist"), client.get<PlacesData>("/household/places"),
      client.get<{ commitments: OwnCommitment[] }>("/me/commitments"), client.get<{ day: string }>("/ledger"),
    ]);
    return { me, checklist, ...places, ...commitments, day: ledger.day };
  }, [client]);
  const state = useOnboarding(load);
  const connect = (url: string) => state.action("link", async () => {
    setSummary(null); setSource("link"); state.setErrors((old) => ({ ...old, file: "" }));
    const result = await client.put<ImportSummary>("/me/calendar-link", { url }); setSummary(result); invalidate(client, "my-calendar"); await state.retry(); return true;
  });
  const upload = (file: File) => state.action("file", async () => {
    setSummary(null); setSource("file"); state.setErrors((old) => ({ ...old, link: "" }));
    if (file.size > 1048576) throw new ApiError(413, "Calendar exceeds 1 MB");
    const result = await client.upload<ImportSummary>(state.data!.me.person_id, file); setSummary(result); invalidate(client, "my-calendar"); await state.retry(); return true;
  });
  const add = (spec: ManualSpec) => state.action("plan", async () => {
    const result = await client.post<{ commitments: OwnCommitment[] }>("/me/commitments", spec); try { window.sessionStorage.setItem(ADDED_KEY, String(result.commitments.length)); } catch { /* storage blocked: the note is skipped */ }
    invalidate(client, "my-calendar");
    navigate(returnTo() === "/app/my-calendar" ? "/app/my-calendar" : keepOrigin("/app/calendar")); return true;
  });
  const skip = async () => {
    const origin = returnTo();
    if (origin) { navigate(origin); return; }
    const checklist = await client.get<Checklist>("/household/checklist");
    const hasCalendar = checklist.people.find((p) => p.person_id === state.data?.me.person_id)?.has_calendar;
    if (!hasCalendar) seen("calendar_skipped", true);
    navigate(hasCalendar ? "/app/understood" : "/app/notes");
  };
  return { ...state, summary, source, connect, upload, add, skip: () => state.action("skip", skip) };
}
