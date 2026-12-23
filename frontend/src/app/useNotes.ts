import { useCallback, useState } from "react";
import api, { ApiError, type Api } from "./api";
import { navigate } from "./navigation";
import { seen } from "./onboarding";
import { invalidate, register } from "./screenCache";
import { useOnboarding } from "./useOnboarding";

type Note = { id: string; kind: "limit" | "preference"; text: string };
export const NOTE_IDEAS = ["Max 1 extra pickup a week", "No plans on Sundays", "I need 30 min after appointments"];
export const loadNotes = (client: Api) => client.get<{ notes: Note[] }>("/me/notes");
register("notes", loadNotes);
export function useNotes(client: Api = api) {
  const [removed, setRemoved] = useState<Note | null>(null);
  const load = useCallback(() => loadNotes(client), [client]);
  const state = useOnboarding(load, { key: "notes", client });
  const add = (text: string, chip = false, same?: Note["kind"]) => state.action("note", async () => {
    const cleaned = text.trim();
    if (!cleaned || cleaned.length > 280) throw new ApiError(422, "Use 1 to 280 characters");
    if (state.data?.notes.some((note) => note.text === cleaned)) return;
    const kind = same ?? (chip ? (cleaned === NOTE_IDEAS[2] ? "preference" : "limit") : (/\d|\b(?:no|never)\b/i.test(cleaned) ? "limit" : "preference"));
    const note = await client.post<Note>("/me/notes", { kind, text: cleaned });
    state.setData((old) => ({ notes: [...old?.notes ?? [], note] })); invalidate(client, "settings"); setRemoved(null); return true;
  });
  const remove = (note: Note) => state.action("note", async () => {
    let gone = false;
    try { await client.remove(`/me/notes/${encodeURIComponent(note.id)}`); }
    catch (error) {
      // Not found means it is already gone: nothing to undo and nothing to report.
      if (!(error instanceof ApiError && error.status === 404)) throw new ApiError(500, "Can’t remove this right now.");
      gone = true;
    }
    state.setData((old) => ({ notes: (old?.notes ?? []).filter((each) => each.id !== note.id) }));
    // Settings shows the count.
    invalidate(client, "settings");
    setRemoved(gone ? null : note);
  });
  const undo = async () => Boolean(removed && await add(removed.text, false, removed.kind));
  return { ...state, add, remove, removed, undo, done: () => { seen("notes_seen", true); navigate("/app"); } };
}
