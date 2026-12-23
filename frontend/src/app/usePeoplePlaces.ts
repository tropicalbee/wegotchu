import { useCallback, useState } from "react";
import api, { ApiError, type Api } from "./api";
import { type Checklist, type Me, type PlacesData } from "./onboarding";
import { refreshFamily } from "./LaptopShell";
import { register } from "./screenCache";
import { useOnboarding } from "./useOnboarding";

export type PersonSpec = { name: string; role: string; can_drive?: boolean; has_agent?: boolean; is_dependent?: boolean; cared_for_by?: string[] };
export async function loadPeoplePlaces(client: Api) {
  if (!client.token()) return { me: null, checklist: { people: [], places_without_travel: [] } as Checklist, places: [] as PlacesData["places"], travel: [] as PlacesData["travel"], suggestions: [] as { name: string; owner_id: string | null }[] };
  const [me, checklist, places, suggestions] = await Promise.all([
    client.get<Me>("/me"), client.get<Checklist>("/household/checklist"), client.get<PlacesData>("/household/places"), client.get<{ suggestions: { name: string; owner_id: string | null }[] }>("/household/places/suggestions"),
  ]);
  return { me, checklist, ...places, suggestions: suggestions.suggestions };
}
register("places", loadPeoplePlaces);

export function usePeoplePlaces(client: Api = api) {
  const [draftPeople, setDraftPeople] = useState<PersonSpec[]>([]);
  const load = useCallback(() => loadPeoplePlaces(client), [client]);
  const state = useOnboarding(load, { key: "places", client });
  const addPerson = (spec: PersonSpec) => state.action("name", async () => {
    if (!client.token()) { setDraftPeople((old) => [...old, spec]); return true; }
    await client.post("/household/people", spec); refreshFamily(client); await state.retry(); return true;
  });
  const saveDrafts = async (ownId: string) => {
    for (const spec of draftPeople) {
      await client.post("/household/people", { ...spec, ...(spec.cared_for_by ? { cared_for_by: spec.cared_for_by.map((id) => id === "you" ? ownId : id) } : {}) });
      setDraftPeople((old) => old.filter((pending) => pending !== spec));
    }
  };
  const addPlace = (name: string, owner_id: string | null = null) => state.action("place", async () => { const place = await client.post<{ id: string }>("/household/places", { name, owner_id }); refreshFamily(client); await state.retry(); return place; });
  const renamePlace = (id: string, name: string) => state.action(`rename:${id}`, async () => { await client.patch(`/household/places/${encodeURIComponent(id)}`, { name }); refreshFamily(client); await state.retry(); return true; });
  const travel = (from_id: string, to_id: string, minutes: number) => state.action(`travel:${from_id}:${to_id}`, async () => {
    if (!Number.isInteger(minutes) || minutes < 1 || minutes > 600) throw new ApiError(422, "Use a whole number from 1 to 600 minutes");
    await client.put("/household/travel", { from_id, to_id, minutes }); refreshFamily(client); await state.retry(); return true;
  });
  return { ...state, draftPeople, addPerson, saveDrafts, addPlace, renamePlace, travel };
}
