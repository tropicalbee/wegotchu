import { useCallback, useState } from "react";
import api, { ApiError, type Api } from "./api";
import { navigate } from "./navigation";
import { seen, type Checklist, type Me, type PlacesData } from "./onboarding";
import { useOnboarding } from "./useOnboarding";

export type ImportSummary = { imported: number; updated: number; removed: number; unknown_locations: string[] };
export type OwnCommitment = { id: string; title: string; start: string; end: string; source: string };
export type ManualSpec = { title: string; start: string; end: string; repeat: "none" | "weekdays" | "weekly"; place_id: string | null; for_person_id: string | null; visibility: "shared" | "busy_only" };
let lastAdded = 0;
export function useCalendar(client: Api = api) {
  const [summary, setSummary] = useState<ImportSummary | null>(() => lastAdded ? { imported: lastAdded, updated: 0, removed: 0, unknown_locations: [] } : null);
  const load = useCallback(async () => {
    const [me, checklist, places, commitments, ledger] = await Promise.all([
      client.get<Me>("/me"), client.get<Checklist>("/household/checklist"), client.get<PlacesData>("/household/places"),
      client.get<{ commitments: OwnCommitment[] }>("/me/commitments"), client.get<{ day: string }>("/ledger"),
    ]);
    return { me, checklist, ...places, ...commitments, day: ledger.day };
  }, [client]);
  const state = useOnboarding(load);
  const connect = (url: string) => state.action("link", async () => {
    const result = await client.put<ImportSummary>("/me/calendar-link", { url }); setSummary(result); await state.retry(); return true;
  });
  const upload = (file: File) => state.action("file", async () => {
    if (file.size > 1048576) throw new ApiError(413, "Calendar exceeds 1 MB");
    const result = await client.upload<ImportSummary>(state.data!.me.person_id, file); setSummary(result); await state.retry(); return true;
  });
  const add = (spec: ManualSpec) => state.action("plan", async () => {
    const result = await client.post<{ commitments: OwnCommitment[] }>("/me/commitments", spec); lastAdded = result.commitments.length; navigate("/app/calendar"); return true;
  });
  const skip = async () => {
    const checklist = await client.get<Checklist>("/household/checklist");
    const hasCalendar = checklist.people.find((p) => p.person_id === state.data?.me.person_id)?.has_calendar;
    if (!hasCalendar) seen("calendar_skipped", true);
    navigate(hasCalendar ? "/app/understood" : "/app/notes");
  };
  return { ...state, summary, connect, upload, add, skip: () => state.action("skip", skip) };
}
