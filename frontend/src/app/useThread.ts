import { useCallback, useEffect, useReducer, useRef, useState } from "react";
import api, { ApiError, type Api } from "./api";
import { onMemberEvents } from "./events";
import { peek, register, store } from "./screenCache";
import { message } from "./useOnboarding";
import { initialThreadState, threadReducer, type Card, type StepLine, type ThreadItem } from "./threadModel";

type Member = { person_id: string; name: string; admin?: boolean };
type Page = { items: ThreadItem[]; next_before: string | null };
type RunDetail = { messages?: { id: string; from_agent: string; kind: string; public_text: string }[]; plans?: { applied: boolean; rejected_for: string | null; rejected_person: string | null }[] };
type Ledger = { person_id: string; name: string; covered: number; total: number }[];
type ChatReply = { kind: "message"; message: Extract<ThreadItem, { kind: "message" }>; offer?: boolean } | { kind: "run" | "change"; run_id: string } | { kind: "answer" | "other"; text: string; cypher?: string };
const personName = (id: string) => id.charAt(0).toUpperCase() + id.slice(1);
type ThreadFirstPage = { items: ThreadItem[]; nextBefore: string | null; viewer: Member; roster: Ledger };
/** The first page of the thread with the viewer and the household roster: what the thread screen needs to draw. */
export async function loadThread(client: Api): Promise<ThreadFirstPage> {
  const [page, viewer, roster] = await Promise.all([client.get<Page>("/thread"), client.get<Member>("/me"), client.get<{ people: Ledger }>("/ledger")]);
  return { items: page.items, nextBefore: page.next_before, viewer, roster: roster.people };
}
register("thread", loadThread);
const detail = (error: unknown) => error instanceof ApiError ? message(error) : "Can’t reach wegotchu. Check your connection.";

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
  // False while a refresh is under way, so its plan cards may still be coming.
  const [settled, setSettled] = useState(false);
  const turn = useRef(0);

  const loadDetails = useCallback(async (items: ThreadItem[], viewer: Member, ledger: Ledger, stale: () => boolean = () => false) => {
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
      if (!mounted.current || stale()) return;
      dispatch({ type: "stepsLoaded", runId: run.run_id, steps: lines });
      for (const planId of run.plan_ids) {
        try {
          const card = await client.get<Card>(`/plans/${encodeURIComponent(planId)}/card`);
          if (mounted.current && !stale()) dispatch({ type: "cardLoaded", card });
        } catch (reason) {
          // A card the server refuses is that plan's own problem; the others still load.
          if (!(reason instanceof ApiError && reason.status >= 400 && reason.status < 500)) throw reason;
        }
      }
    }
  }, [client]);

  const read = useCallback(async (stale: () => boolean) => {
    const first = await loadThread(client);
    if (!mounted.current || stale()) return;
    const { items, viewer, roster } = first;
    me.current = viewer;
    people.current = roster;
    setPeople(roster);
    if (!paged.current) { nextBefore.current = first.nextBefore; store(client, "thread", first); }
    setMember(viewer);
    dispatch({ type: "loaded", items, nextBefore: nextBefore.current });
    await loadDetails(items, viewer, roster, stale);
  }, [client, loadDetails]);

  const refresh = useCallback(async () => {
    const mine = ++turn.current;
    setSettled(false);
    // A newer refresh owns the screen: this one writes nothing more, not even its failure.
    const stale = () => mine !== turn.current;
    try { await read(stale); }
    catch (reason) {
      if (stale()) return;
      if (mounted.current && !me.current) dispatch({ type: "failed" });
      throw reason;
    } finally { if (mounted.current && !stale()) setSettled(true); }
  }, [read]);

  useEffect(() => {
    mounted.current = true;
    const online = () => { dispatch({ type: "offline", offline: false }); void refresh().catch((reason) => { if (mounted.current) setError(detail(reason)); }); };
    const offline = () => dispatch({ type: "offline", offline: true });
    window.addEventListener("online", online);
    window.addEventListener("offline", offline);
    if (!navigator.onLine) offline();
    void refresh().catch((reason) => { if (mounted.current) setError(detail(reason)); });
    const leave = onMemberEvents(client, (failure) => {
      if (failure !== undefined) { if (mounted.current) setError(detail(failure)); return; }
      void refresh().catch((reason) => { if (mounted.current) setError(detail(reason)); });
    });
    return () => { mounted.current = false; leave(); window.removeEventListener("online", online); window.removeEventListener("offline", offline); };
  }, [client, refresh]);

  const action = useCallback(async (key: string, work: () => Promise<void>) => {
    if (busy.current.has(key)) return;
    busy.current.add(key);
    setPending((current) => ({ ...current, [key]: true }));
    setFailed((current) => ({ ...current, [key]: false }));
    setError("");
    try { await work(); } catch (reason) { if (mounted.current) setError(detail(reason)); }
    finally { busy.current.delete(key); if (mounted.current) setPending((current) => ({ ...current, [key]: false })); }
  }, []);

  // "Did a plan change?" under the sender's newest message; in memory only, so only they see it.
  const [offer, setOffer] = useState<{ messageId: string; text: string } | null>(null);
  const send = useCallback(async (text: string) => {
    const clean = text.trim();
    if (!clean) return;
    let sent = false;
    await action("send", async () => {
      setOffer(null);
      const reply = await client.post<ChatReply>("/chat", { text: clean });
      sent = true;
      if (reply.kind === "message") {
        if (reply.offer) setOffer({ messageId: reply.message.id, text: clean });
        dispatch({ type: "olderLoaded", items: [{ ...reply.message, kind: "message" }], nextBefore: nextBefore.current });
      } else if ("text" in reply) {
        const id = `local:${++serial.current}`;
        const ts = new Date().toISOString();
        dispatch({ type: "localAdded", item: { id, kind: "question", text: clean, ts } });
        dispatch({ type: "localAdded", item: { id: `${id}:answer`, kind: reply.kind === "answer" ? "answer" : "other", text: reply.text, ts, cypher: reply.cypher, replyTo: id } });
      }
      await refresh();
    });
    return sent;
  }, [action, client, refresh]);

  const findFix = useCallback(() => action("send", async () => {
    if (!offer) return;
    setOffer(null);
    let reply: ChatReply;
    try { reply = await client.post<ChatReply>("/chat", { text: offer.text, find_fix: true }); }
    catch (reason) { if (mounted.current) setOffer((now) => now ?? offer); throw reason; }
    // The message is already in the thread, so only an answer such as "Which plan changed" is added.
    if ("text" in reply) dispatch({ type: "localAdded", item: { id: `local:${++serial.current}`, kind: "answer", text: reply.text, ts: new Date().toISOString() } });
    await refresh();
  }), [action, client, offer, refresh]);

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
  return { offer, findFix, dismissOffer: () => setOffer(null), state, member, people: crew, pending, failed, error, settled, send, approve: (id: string, personId?: string) => decide(id, "approve", { personId }), decline: (id: string, opts?: { reason?: string; personId?: string }) => decide(id, "decline", opts), cancel, apply, overrule, loadOlder, retry, download, thatsRight: (messageId: string) => dispatch({ type: "thatsRight", messageId }), personName };
}
