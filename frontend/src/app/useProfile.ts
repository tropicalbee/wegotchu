import { useCallback } from "react";
import api, { ApiError, type Api } from "./api";
import { refreshFamily } from "./LaptopShell";
import { invalidate, register } from "./screenCache";
import { useOnboarding } from "./useOnboarding";

export type Cover = { key: string; who: string; line: string; reason: string | null; date: string };
type Profile = { id: string; name: string; role: string | null; family: string; canDrive: boolean; covers: Cover[] };
type Entry = { date: string; by_id: string; by: string; for_id: string; for: string; reason: string | null };
type Node = { data: { id: string; type: string; name?: string; role?: string | null; can_drive?: boolean } };

async function loadProfile(client: Api): Promise<Profile> {
  const [me, graph, ledger] = await Promise.all([
    client.get<{ person_id: string; name: string; household_name?: string | null }>("/me"),
    client.get<{ nodes: Node[] }>("/household/graph"),
    client.get<{ mine: Entry[] }>("/ledger"),
  ]);
  const id = me.person_id;
  const own = graph.nodes.find((node) => node.data.type === "Person" && node.data.id === id)?.data;
  // `mine` is your newest three, given or received; the family's own list is capped and could miss yours.
  const covers = ledger.mine.map((entry, index) => {
    const mine = entry.by_id === id;
    return {
      key: `${entry.date}:${entry.by_id}:${entry.for_id}:${index}`,
      who: mine ? entry.for : entry.by,
      line: mine ? `You covered for ${entry.for}` : `${entry.by} covered for you`,
      reason: entry.reason,
      date: entry.date,
    };
  });
  return { id, name: own?.name ?? me.name, role: own?.role || null, family: me.household_name || "Our family", canDrive: Boolean(own?.can_drive), covers };
}
register("profile", loadProfile);

/** The signed-in member's own page: who they are, whether they drive, and their covers. */
export function useProfile(client: Api = api) {
  const load = useCallback(() => loadProfile(client), [client]);
  const { status, data, errors, pending, retry, action, setData } = useOnboarding(load, { key: "profile", client });

  const patch = (id: string, changes: object) => client.patch(`/household/people/${encodeURIComponent(id)}`, changes);

  /** True when there is nothing left to save and the sheet may close. */
  const save = (next: { name: string; role: string }) => action("save", async () => {
    if (!data) return false;
    const name = next.name.trim();
    const role = next.role.trim();
    if (!name || name.length > 40) throw new ApiError(422, "Write a name of 1 to 40 characters.");
    if (role.length > 40) throw new ApiError(422, "Keep that to 40 characters.");
    const changes = { ...(name !== data.name && { name }), ...(role !== (data.role ?? "") && { role }) };
    if (!Object.keys(changes).length) return true;
    await patch(data.id, changes);
    invalidate(client, "settings");
    invalidate(client, "covered");
    refreshFamily(client);
    setData((old) => old && { ...old, name, role: role || null });
    return true;
  });

  const setDrive = (on: boolean) => action("drive", async () => {
    if (!data) return;
    const show = (canDrive: boolean) => setData((old) => old && { ...old, canDrive });
    show(on);
    try { await patch(data.id, { can_drive: on }); }
    catch (reason) { show(!on); throw reason; }
  });

  return { status, data, errors, pending, save, setDrive, retry };
}
