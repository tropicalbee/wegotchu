import { useCallback, useEffect, useRef, useState } from "react";
import api, { type Api } from "./api";
import { onMemberEvents } from "./events";
import { buildForYou, type ForYouNote, type Inbox, type InboxItem } from "./forYou";
import { peek, store } from "./screenCache";
import type { Card } from "./threadModel";

type Person = { person_id: string; name: string };
type Data = { inbox: InboxItem[]; viewerId: string; people: Person[] };

/** The inbox behind the bell. `arrived` is the newest request that came in since the page opened. */
export function useForYou(client: Api = api) {
  // The last inbox, so the badge does not blink on a screen change; the cache empties on sign-out.
  const [data, setData] = useState<Data | null>(() => peek<Data>(client, "for-you") ?? null);
  const [cards, setCards] = useState<Record<string, Card>>({});
  const [failed, setFailed] = useState(false);
  const [arrived, setArrived] = useState<ForYouNote | null>(null);
  const mounted = useRef(false);
  const latest = useRef(0);

  const refresh = useCallback(async () => {
    const turn = ++latest.current;
    const stale = () => !mounted.current || turn !== latest.current;
    let next: Data;
    try {
      const [inbox, viewer, ledger] = await Promise.all([client.get<Inbox>("/me/inbox"), client.get<Person>("/me"), client.get<{ people: Person[] }>("/ledger")]);
      next = { inbox: inbox?.items ?? [], viewerId: viewer.person_id, people: ledger.people };
    } catch {
      if (!stale()) setFailed(true);
      return;
    }
    if (stale()) return;
    setData(next);
    store(client, "for-you", next);

    // The seen plans live in the screen cache: they outlast a screen change and empty on sign-out.
    const seen = peek<Set<string>>(client, "for-you-seen");
    const requests = next.inbox.filter((item) => item.kind === "approval_requested");
    store(client, "for-you-seen", new Set([...(seen ?? []), ...requests.map((item) => item.plan_id)]));
    const newest = seen && requests.filter((item) => !seen.has(item.plan_id)).sort((a, b) => Date.parse(b.created_at) - Date.parse(a.created_at))[0];
    if (newest) setArrived(buildForYou({ ...next, inbox: [newest], cards: {}, now: new Date() }).needs[0]);

    // Declined notes need their card (the reason and what happens next), and no decline state is final.
    for (const item of next.inbox) {
      if (item.kind !== "plan_declined") continue;
      try {
        const card = await client.get<Card>(`/plans/${encodeURIComponent(item.plan_id)}/card`);
        if (!stale()) setCards((current) => ({ ...current, [card.plan_id]: card }));
      } catch {
        // A missing card only hides that one note.
      }
    }
  }, [client]);

  useEffect(() => {
    mounted.current = true;
    const again = () => void refresh();
    window.addEventListener("online", again);
    const leave = onMemberEvents(client, again);
    again();
    return () => { mounted.current = false; leave(); window.removeEventListener("online", again); };
  }, [client, refresh]);

  // Not memoised: day labels must follow the clock past midnight.
  const forYou = buildForYou({ inbox: data?.inbox ?? [], cards, people: data?.people ?? [], viewerId: data?.viewerId ?? "", now: new Date() });
  const status: "loading" | "ready" | "error" = data ? "ready" : failed ? "error" : "loading";
  return { forYou, status, retry: refresh, arrived };
}
