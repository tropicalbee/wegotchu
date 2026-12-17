import { useCallback, useState } from "react";
import api, { ApiError, type Api } from "./api";
import { navigate } from "./navigation";
import { seen } from "./onboarding";
import { register } from "./screenCache";
import { useOnboarding } from "./useOnboarding";

type Note = { id: string; kind: "limit" | "preference"; text: string };
export const NOTE_IDEAS = ["Max 1 extra pickup a week", "No plans on Sundays", "I need 30 min after appointments"];
export const loadNotes = (client: Api) => client.get<{ notes: Note[] }>("/me/notes");
register("notes", loadNotes);
export function useNotes(client: Api = api) {
  const [used, setUsed] = useState<string[]>([]);
  const load = useCallback(() => loadNotes(client), [client]);
  const state = useOnboarding(load, { key: "notes", client });
  const add = (text: string, chip = false) => state.action("note", async () => {
    const cleaned = text.trim();
    if (!cleaned || cleaned.length > 280) throw new ApiError(422, "Use 1 to 280 characters");
    if (used.includes(cleaned) || state.data?.notes.some((note) => note.text === cleaned)) return;
    const kind = chip ? (cleaned === NOTE_IDEAS[2] ? "preference" : "limit") : (/\d|\b(?:no|never)\b/i.test(cleaned) ? "limit" : "preference");
    const note = await client.post<Note>("/me/notes", { kind, text: cleaned });
    setUsed((old) => [...old, cleaned]); state.setData((old) => ({ notes: [...old?.notes ?? [], note] })); return true;
  });
  return { ...state, used, add, done: () => { seen("notes_seen", true); navigate("/app"); } };
}
