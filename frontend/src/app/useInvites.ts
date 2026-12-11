import { useCallback, useEffect, useRef, useState } from "react";
import api, { type Api } from "./api";
import { seen, type Checklist, type Me } from "./onboarding";
import { useOnboarding } from "./useOnboarding";

export function useInvites(client: Api = api) {
  const load = useCallback(async () => { const [checklist, me] = await Promise.all([client.get<Checklist>("/household/checklist"), client.get<Me>("/me")]); return { ...checklist, me }; }, [client]);
  const state = useOnboarding(load);
  const invites = useRef(new Map<string, { code: string; created: number }>());
  const [copied, setCopied] = useState<Record<string, boolean>>({});
  const [links, setLinks] = useState<Record<string, string>>({});
  const timers = useRef<ReturnType<typeof setTimeout>[]>([]);
  useEffect(() => {
    seen("invites_visited", true);
    const timer = setInterval(() => { if (document.visibilityState === "visible") void state.retry(); }, 10000);
    return () => { clearInterval(timer); timers.current.forEach(clearTimeout); };
  }, [state.retry]);
  useEffect(() => { for (const person of state.data?.people ?? []) if (person.joined) invites.current.delete(person.person_id); }, [state.data]);
  const send = (personId: string, share: boolean) => state.action(personId, async () => {
    const person = state.data?.people.find((p) => p.person_id === personId);
    let held = invites.current.get(personId);
    if (!held || person?.joined || Date.now() - held.created >= 23 * 3600000) {
      const reply = await client.post<{ code: string }>("/household/invites", { person_id: personId });
      held = { code: reply.code, created: Date.now() }; invites.current.set(personId, held);
    }
    const url = `${location.origin}/app/join#code=${encodeURIComponent(held.code)}`;
    if (share && window.isSecureContext && navigator.share) {
      try { await navigator.share({ title: "Join our family", text: "Join our family on wegotchu", url }); return; }
      catch (error) { if (error instanceof Error && error.name === "AbortError") return; }
    }
    if (navigator.clipboard?.writeText) {
      try {
        await navigator.clipboard.writeText(url); setCopied((old) => ({ ...old, [personId]: true }));
        timers.current.push(setTimeout(() => setCopied((old) => ({ ...old, [personId]: false })), 2000)); return;
      } catch { /* The selectable link works when clipboard permission is denied. */ }
    }
    setLinks((old) => ({ ...old, [personId]: url }));
  });
  return { ...state, send, copied, links };
}
