import { useCallback, useEffect, useReducer, useRef, useState } from "react";
import api, { ApiError, type Api } from "./api";
import { buildForYou, type Inbox, type InboxItem } from "./forYou";
import { peek, register, store } from "./screenCache";
import { initialThreadState, threadReducer, type Card, type StepLine, type ThreadItem } from "./threadModel";

type Member = { person_id: string; name: string; admin?: boolean };
type Page = { items: ThreadItem[]; next_before: string | null };
type RunDetail = { messages?: { id: string; from_agent: string; kind: string; public_text: string }[]; plans?: { applied: boolean; rejected_for: string | null; rejected_person: string | null }[] };
type Ledger = { person_id: string; name: string; covered: number; total: number }[];
type ChatReply = { kind: "message"; message: Extract<ThreadItem, { kind: "message" }> } | { kind: "run" | "change"; run_id: string } | { kind: "answer" | "other"; text: string; cypher?: string };
const personName = (id: string) => id.charAt(0).toUpperCase() + id.slice(1);
type ThreadFirstPage = { items: ThreadItem[]; nextBefore: string | null; viewer: Member; roster: Ledger };
/** The first page of the thread with the viewer and the household roster: what the thread screen needs to draw. */
export async function loadThread(client: Api): Promise<ThreadFirstPage> {
  const [page, viewer, roster] = await Promise.all([client.get<Page>("/thread"), client.get<Member>("/me"), client.get<{ people: Ledger }>("/ledger")]);
  return { items: page.items, nextBefore: page.next_before, viewer, roster: roster.people };
}
register("thread", loadThread);
const detail = (error: unknown) => error instanceof ApiError ? error.detail : "Can’t reach wegotchu. Check your connection.";

export function useThread(client: Api = api) {
  const [seed] = useState(() => peek<ThreadFirstPage>(client, "thread"));
  const [state, dispatch] = useReducer(threadReducer, initialThreadState, (initial) => seed ? threadReducer(initial, { type: "loaded", items: seed.items, nextBefore: seed.nextBefore }) : initial);
  const [member, setMember] = useState<Member | null>(seed?.viewer ?? null);
  const [pending, setPending] = useState<Record<string, boolean>>({});
  const [failed, setFailed] = useState<Record<string, boolean>>({});
  const [error, setError] = useState("");
  const mounted = useRef(false);
  const busy = useRef(new Set<string>());
  const me = useRef<Member | null>(seed?.viewer ?? null);
  const people = useRef<Ledger>(seed?.roster ?? []);
  const [crew, setPeople] = useState<Ledger>(seed?.roster ?? []);
  const nextBefore = useRef<string | null>(seed?.nextBefore ?? null);
  const paged = useRef(false);
  const serial = useRef(0);
  const [inbox, setInbox] = useState<InboxItem[] | null>(null);
  // Read only while there is no inbox, and kept apart from `error`, which every action clears.
  const [loadFailed, setLoadFailed] = useState(false);

  const loadDetails = useCallback(async (items: ThreadItem[], viewer: Member, ledger: Ledger) => {
    const runs = items.filter((item): item is Extract<ThreadItem, { kind: "run" }> => item.kind === "run");
    for (const run of runs) {
      const full = await client.get<RunDetail>(`/runs/${encodeURIComponent(run.run_id)}`);
      const applied = full.plans?.some((plan) => plan.applied) ?? false;
      const lines: StepLine[] = (full.messages ?? []).filter((message) => !message.from_agent.includes(":") && message.from_agent !== "coordinator" && ledger.some((person) => person.person_id === message.from_agent)).map((message) => ({
        id: message.id,
        kind: message.from_agent === viewer.person_id ? "own" : message.kind === "counter" ? "counter" : "other",
        person_id: message.from_agent,
        name: ledger.find((person) => person.person_id === message.from_agent)?.name,
        message_id: message.id,
        text: message.public_text,
        decision: !applied && message.from_agent === viewer.person_id && ["accept", "counter"].includes(message.kind) ? message.kind as "accept" | "counter" : undefined,
      }));
      const fairness = full.plans?.find((plan) => plan.rejected_for === "fairness");
      const covered = ledger.find((person) => person.person_id === fairness?.rejected_person);
      if (covered) lines.push({ id: `${run.run_id}:fairness`, kind: "fairness", person_id: covered.person_id, text: `not ${covered.name} again, ${covered.name} covered ${covered.covered} of the last ${covered.total}.` });
      if (!mounted.current) return;
      dispatch({ type: "stepsLoaded", runId: run.run_id, steps: lines });
      for (const planId of run.plan_ids) {
        const card = await client.get<Card>(`/plans/${encodeURIComponent(planId)}/card`);
        if (mounted.current) dispatch({ type: "cardLoaded", card });
      }
    }
  }, [client]);

  const refresh = useCallback(async () => {
    const [first, waiting] = await Promise.all([loadThread(client), client.get<Inbox>("/me/inbox")]).catch((reason: unknown) => {
      if (mounted.current) setLoadFailed(true);
      throw reason;
    });
    if (!mounted.current) return;
    const { items, viewer, roster } = first;
    me.current = viewer;
    people.current = roster;
    setPeople(roster);
    setInbox(waiting?.items ?? []);
    if (!paged.current) { nextBefore.current = first.nextBefore; store(client, "thread", first); }
    setMember(viewer);
    dispatch({ type: "loaded", items, nextBefore: nextBefore.current });
    await loadDetails(items, viewer, roster);
    const loaded = new Set(items.flatMap((item) => item.kind === "run" ? item.plan_ids : []));
    // Declined notes need their card (the reason and what happens next), and no decline state is final.
    for (const item of waiting?.items ?? []) {
      if (item.kind !== "plan_declined" || loaded.has(item.plan_id)) continue;
      try {
        const card = await client.get<Card>(`/plans/${encodeURIComponent(item.plan_id)}/card`);
        if (mounted.current) dispatch({ type: "cardLoaded", card });
      } catch {
        // A missing card only hides that one note; the thread itself is fine.
      }
    }
  }, [client, loadDetails]);

  useEffect(() => {
    mounted.current = true;
    const abort = new AbortController();
    const online = () => { dispatch({ type: "offline", offline: false }); void refresh().catch((reason) => { if (mounted.current) setError(detail(reason)); }); };
    const offline = () => dispatch({ type: "offline", offline: true });
    window.addEventListener("online", online);
    window.addEventListener("offline", offline);
    if (!navigator.onLine) offline();
    void refresh().catch((reason) => { if (mounted.current) { setError(detail(reason)); if (!seed) dispatch({ type: "failed" }); } });
    void client.stream("/me/events", () => { void refresh().catch((reason) => { if (mounted.current) setError(detail(reason)); }); }, abort.signal).catch((reason) => { if (!abort.signal.aborted && mounted.current) setError(detail(reason)); });
    return () => { mounted.current = false; abort.abort(); window.removeEventListener("online", online); window.removeEventListener("offline", offline); };
  }, [client, refresh, seed]);

  const action = useCallback(async (key: string, work: () => Promise<void>) => {
    if (busy.current.has(key)) return;
    busy.current.add(key);
    setPending((current) => ({ ...current, [key]: true }));
    setFailed((current) => ({ ...current, [key]: false }));
    setError("");
    try { await work(); } catch (reason) { if (mounted.current) setError(detail(reason)); }
    finally { busy.current.delete(key); if (mounted.current) setPending((current) => ({ ...current, [key]: false })); }
  }, []);

  const send = useCallback(async (text: string) => {
    const clean = text.trim();
    if (!clean) return;
    await action("send", async () => {
      const reply = await client.post<ChatReply>("/chat", { text: clean });
      if (reply.kind === "message") {
        dispatch({ type: "olderLoaded", items: [{ ...reply.message, kind: "message" }], nextBefore: nextBefore.current });
      } else if ("text" in reply) {
        const id = `local:${++serial.current}`;
        const ts = new Date().toISOString();
        dispatch({ type: "localAdded", item: { id, kind: "question", text: clean, ts } });
        dispatch({ type: "localAdded", item: { id: `${id}:answer`, kind: reply.kind === "answer" ? "answer" : "other", text: reply.text, ts, cypher: reply.cypher, replyTo: id } });
      }
      await refresh();
    });
  }, [action, client, refresh]);

  const decide = useCallback((planId: string, decision: "approve" | "decline", opts?: { personId?: string; reason?: string }) => action(planId, async () => {
    const viewer = me.current?.person_id;
    const personId = opts?.personId ?? viewer;
    const reason = decision === "decline" ? opts?.reason?.trim() : undefined;
    try {
      await client.post(`/plans/${encodeURIComponent(planId)}/approve`, { person_id: personId, decision, ...(reason ? { reason } : {}) });
    } catch (reason) {
      // Only a failed save is "couldn’t save your answer"; a failed refresh or apply is not.
      if (mounted.current) setFailed((current) => ({ ...current, [planId]: true }));
      throw reason;
    }
    dispatch({ type: "decided", planId, decision, personId, own: personId === viewer });
    await refresh();
  }), [action, client, refresh]);

  const cancel = useCallback((planId: string) => action(planId, async () => { await client.post(`/plans/${encodeURIComponent(planId)}/cancel`, {}); await refresh(); }), [action, client, refresh]);
  const apply = useCallback((planId: string) => action(planId, async () => { await client.post(`/plans/${encodeURIComponent(planId)}/apply`, {}); await refresh(); }), [action, client, refresh]);
  const overrule = useCallback((runId: string, messageId: string) => action(messageId, async () => {
    await client.post(`/runs/${encodeURIComponent(runId)}/overrule`, { message_id: messageId });
    dispatch({ type: "overruled", runId, messageId });
    await refresh();
  }), [action, client, refresh]);
  const loadOlder = useCallback(() => action("older", async () => {
    if (!nextBefore.current) return;
    const page = await client.get<Page>(`/thread?before=${encodeURIComponent(nextBefore.current)}`);
    paged.current = true;
    nextBefore.current = page.next_before;
    dispatch({ type: "olderLoaded", items: page.items, nextBefore: page.next_before });
    if (me.current) await loadDetails(page.items, me.current, people.current);
  }), [action, client, loadDetails]);
  const retry = useCallback(() => action("retry", refresh), [action, refresh]);
  const download = useCallback(() => action("download", async () => { if (me.current) await client.download(`/export/${encodeURIComponent(me.current.person_id)}.ics`); }), [action, client]);
  const viewerId = member?.person_id ?? "";
  // Not memoised: day labels must follow the clock past midnight.
  const forYou = buildForYou({ inbox: inbox ?? [], cards: state.cards, people: crew, viewerId, now: new Date() });
  const forYouStatus: "loading" | "ready" | "error" = inbox ? "ready" : loadFailed ? "error" : "loading";
  return { state, member, people: crew, pending, failed, error, forYou, forYouStatus, send, approve: (id: string, personId?: string) => decide(id, "approve", { personId }), decline: (id: string, opts?: { reason?: string; personId?: string }) => decide(id, "decline", opts), cancel, apply, overrule, loadOlder, retry, download, thatsRight: (messageId: string) => dispatch({ type: "thatsRight", messageId }), personName };
}
