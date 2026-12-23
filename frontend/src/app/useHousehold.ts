import { useCallback, useEffect, useRef, useState } from "react";
import { ApiError, type Api } from "./api";
import { copyText } from "./copy";
import { refreshFamily } from "./LaptopShell";
import { navigate } from "./navigation";
import { useOnboarding } from "./useOnboarding";
import type { PersonSpec } from "./usePeoplePlaces";

export type Member = {
  id: string;
  name: string;
  role: string;
  status?: string;
  joined: boolean | null;
  signed_in: boolean | null;
  you: boolean;
  admin: boolean;
  has_agent: boolean;
  is_dependent: boolean;
  can_drive: boolean;
  invite?: "none" | "waiting" | "expired" | null;
};
type AdminView = { household_name: string | null; timezone: string; people: Member[]; places_count: number; places_without_travel: { id: string; name: string }[] };
type Usage = { used: number; limit: number; resets_at: string };

function memberStatus(person: Member) {
  if (person.you) return person.admin ? "You, the admin" : "You";
  if (!person.has_agent) return "No phone. In every plan";
  if (person.joined) return person.signed_in ? "Joined" : "Signed out";
  if (person.invite === "waiting") return "Hasn’t joined yet";
  return person.invite === "expired" ? "Invite expired" : "Not invited yet";
}

export function useHousehold(client: Api) {
  const guard = async <T,>(run: () => Promise<T>): Promise<T> => {
    try { return await run(); } catch (error) { if (error instanceof ApiError && error.status === 403) navigate("/app/settings"); throw error; }
  };
  const load = useCallback(async () => {
    try {
      const [admin, usage] = await Promise.all([client.get<AdminView>("/household/admin"), client.get<Usage>("/household/usage")]);
      return { ...admin, usage, people: admin.people.map((person) => ({ ...person, status: memberStatus(person) })) };
    } catch (error) { if (error instanceof ApiError && error.status === 403) navigate("/app/settings"); throw error; }
  }, [client]);
  const state = useOnboarding(load);
  const links = useRef(new Map<string, { code: string; created: number }>());
  const [linksByPerson, setLinksByPerson] = useState<Record<string, string>>({});
  const [recovery, setRecovery] = useState("");
  const [copiedByPerson, setCopiedByPerson] = useState<Record<string, boolean>>({});
  const copyTimers = useRef<ReturnType<typeof setTimeout>[]>([]);
  useEffect(() => () => copyTimers.current.forEach(clearTimeout), []);
  const revoke = (personId: string) => state.action("revoke", () => guard(async () => { await client.post(`/household/people/${encodeURIComponent(personId)}/revoke-tokens`, {}); await state.retry(); return true; }));
  const setAdmin = (personId: string, admin: boolean) => state.action("admin", () => guard(async () => { await client.patch(`/household/people/${encodeURIComponent(personId)}`, { admin }); refreshFamily(client); await state.retry(); return true; }));
  const removePerson = (personId: string) => state.action("remove", () => guard(async () => { await client.remove(`/household/people/${encodeURIComponent(personId)}`); refreshFamily(client); await state.retry(); return true; }));
  const save = (person: Member | null, spec: PersonSpec) => state.action("save", () => guard(async () => {
    if (person) {
      const patch: Record<string, unknown> = {};
      if (spec.name !== person.name) patch.name = spec.name;
      if (spec.role !== person.role) patch.role = spec.role;
      if (spec.can_drive !== person.can_drive) patch.can_drive = spec.can_drive;
      if (Object.keys(patch).length) await client.patch(`/household/people/${encodeURIComponent(person.id)}`, patch);
    } else await client.post("/household/people", spec);
    refreshFamily(client); await state.retry(); return true;
  }));
  const send = (person: Member, share = true) => state.action("send", () => guard(async () => {
    let held = links.current.get(person.id);
    if (!held || person.joined || Date.now() - held.created >= 23 * 3600000) {
      const reply = await client.post<{ code: string }>("/household/invites", { person_id: person.id });
      held = { code: reply.code, created: Date.now() }; links.current.set(person.id, held);
      // Not awaited: sharing and copying must stay close to the tap.
      void state.retry();
    }
    const url = `${location.origin}/app/join#code=${encodeURIComponent(held.code)}`;
    if (share && navigator.share && window.isSecureContext) {
      try { await navigator.share({ title: "Join our family", text: "Join our family on wegotchu", url }); return; }
      catch (error) { if (error instanceof Error && error.name === "AbortError") return; }
    }
    if (await copyText(url)) { setCopiedByPerson((old) => ({ ...old, [person.id]: true })); copyTimers.current.push(setTimeout(() => setCopiedByPerson((old) => ({ ...old, [person.id]: false })), 2000)); return; }
    setLinksByPerson((old) => ({ ...old, [person.id]: url }));
  }));
  const rotateRecovery = () => state.action("recovery", () => guard(async () => { const reply = await client.post<{ recovery_code: string }>("/me/recovery-code", {}); setRecovery(reply.recovery_code); }));
  const clearErrors = () => state.setErrors((old) => ({ ...old, save: "", send: "", revoke: "", admin: "", remove: "" }));
  return { ...state, clearErrors, revoke, save, setAdmin, removePerson, send, linksByPerson, copiedByPerson, recovery, closeRecovery: () => setRecovery(""), rotateRecovery };
}
