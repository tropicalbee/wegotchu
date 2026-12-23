import { useCallback, useEffect, useReducer, useRef, useState } from "react";
import api, { ApiError, type Api } from "./api";
import { onMemberEvents } from "./events";
import { canOfferAlerts } from "./push";
import { peek, register, store } from "./screenCache";
import { message } from "./useOnboarding";
import { initialThreadState, threadReducer, type Card, type Choice, type LocalItem, type StepLine, type ThreadItem } from "./threadModel";

type Member = { person_id: string; name: string; admin?: boolean; timezone?: string | null };
type Page = { items: ThreadItem[]; next_before: string | null };
type RunDetail = { messages?: { id: string; from_agent: string; kind: string; public_text: string }[]; plans?: { applied: boolean; rejected_for: string | null; rejected_person: string | null }[] };
type Ledger = { person_id: string; name: string; covered: number; total: number }[];
const MORE = "You mentioned something else too. Send it as its own message, so nothing gets lost.";
type ChatReply = { kind: "message"; message: Extract<ThreadItem, { kind: "message" }>; offer?: boolean } | { kind: "run" | "change"; run_id: string; more?: boolean } | { kind: "answer" | "other"; text: string; cypher?: string; choices?: Choice[] };
// randomUUID is missing on plain http.
const newId = () => globalThis.crypto?.randomUUID?.() ?? `${Date.now().toString(36)}-${Math.random().toString(36).slice(2, 12)}`;
// A run keeps the words without the name, as the server's without_name does.
const bare = (text: string) => text.replace(/@?\bwegotchu\b[,:]?/gi, " ").split(/\s+/).filter(Boolean).join(" ");
const keyOf = (item: ThreadItem) => item.kind === "run" ? item.run_id : item.id;
const authorOf = (item: ThreadItem) => item.kind === "run" ? item.reporter_id : item.person_id;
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

  // Set when the server says the plan moved on: its sentence shows, with nothing to retry.
  const [conflict, setConflict] = useState(false);
  const action = useCallback(async (key: string, work: () => Promise<void>, onPlan = false) => {
    if (busy.current.has(key)) return;
    busy.current.add(key);
    setPending((current) => ({ ...current, [key]: true }));
    setFailed((current) => ({ ...current, [key]: false }));
    setError("");
    setConflict(false);
    try { await work(); }
    catch (reason) {
      const moved = onPlan && reason instanceof ApiError && reason.status === 409;
      if (moved) await refresh().catch(() => undefined);
      if (mounted.current) { setError(detail(reason)); setConflict(moved); }
    }
    finally { busy.current.delete(key); if (mounted.current) setPending((current) => ({ ...current, [key]: false })); }
  }, [refresh]);

  // One id per message until it gets through, so a lost reply never sends it twice.
  const ids = useRef(new Map<string, string>());
  const chat = useCallback(async (key: string, body: { text: string; find_fix?: boolean; about?: string; change?: Choice["change"] }) => {
    const id = ids.current.get(key) ?? newId();
    ids.current.set(key, id);
    const reply = await client.post<ChatReply>("/chat", { ...body, client_id: id });
    ids.current.delete(key);
    // Only the sender sees it, once: the run covers one of the two things they said.
    if ("run_id" in reply && reply.more) dispatch({ type: "localAdded", item: { id: `local:${++serial.current}`, kind: "answer", text: MORE, ts: new Date().toISOString() } });
    return reply;
  }, [client]);
  const shown = useRef(state.items);
  shown.current = state.items;
  const seenIds = () => new Set(shown.current.map(keyOf));
  // What is on its way: the sender's words (null when already on screen) and whether wegotchu is at work on them.
  const [outgoing, setWaiting] = useState<{ text: string | null; typing: boolean; before: Set<string> } | null>(null);
  // Hidden in the same render the real thing shows up, even if it beats the reply.
  const waiting = outgoing && !state.items.some((item) => !outgoing.before.has(keyOf(item)) && authorOf(item) === member?.person_id && (outgoing.text === null ? item.kind === "run" : bare(item.text) === bare(outgoing.text))) ? outgoing : null;

  // "Did a plan change?" under the sender's newest message; in memory only, so only they see it.
  const [offer, setOffer] = useState<{ messageId: string; text: string } | null>(null);
  const send = useCallback(async (text: string) => {
    const clean = text.trim();
    if (!clean) return;
    let sent = false;
    if (busy.current.has("send")) return sent;
    await action("send", async () => {
      setOffer(null);
      const before = seenIds();
      setWaiting({ text: clean, typing: /@wegotchu\b/i.test(clean), before });
      let reply: ChatReply;
      try { reply = await chat(clean, { text: clean }); }
      catch (reason) {
        // The reply can be lost after the message arrived; then the box should not give it back.
        const page = await client.get<Page>("/thread").catch(() => null);
        sent = Boolean(page?.items.some((item) => bare(item.text) === bare(clean) && !before.has(keyOf(item)) && authorOf(item) === me.current?.person_id));
        if (!sent) throw reason;
        ids.current.delete(clean);
        await refresh();
        return;
      }
      sent = true;
      // Cleared in the same render as what replaces it; a run only arrives with the refresh.
      if (reply.kind === "message" || "text" in reply) setWaiting(null);
      if (reply.kind === "message") {
        if (reply.offer) setOffer({ messageId: reply.message.id, text: clean });
        dispatch({ type: "olderLoaded", items: [{ ...reply.message, kind: "message" }], nextBefore: nextBefore.current });
      } else if ("text" in reply) {
        const id = `local:${++serial.current}`;
        const ts = new Date().toISOString();
        dispatch({ type: "localAdded", item: { id, kind: "question", text: clean, ts } });
        dispatch({ type: "localAdded", item: { id: `${id}:answer`, kind: reply.kind === "answer" ? "answer" : "other", text: reply.text, ts, cypher: reply.cypher, replyTo: id, choices: reply.choices, ask: clean } });
      }
      await refresh();
    });
    setWaiting(null);
    return sent;
  }, [action, chat, client, refresh]);

  const findFix = useCallback(() => action("send", async () => {
    if (!offer) return;
    setOffer(null);
    setWaiting({ text: null, typing: true, before: seenIds() });
    let reply: ChatReply;
    try { reply = await chat(`fix:${offer.text}`, { text: offer.text, find_fix: true }); }
    catch (reason) { if (mounted.current) { setOffer((now) => now ?? offer); setWaiting(null); } throw reason; }
    // The message is already in the thread, so only an answer such as "Which plan changed" is added.
    if ("text" in reply) { setWaiting(null); dispatch({ type: "localAdded", item: { id: `local:${++serial.current}`, kind: "answer", text: reply.text, ts: new Date().toISOString(), choices: reply.choices, ask: offer.text } }); }
    await refresh().finally(() => setWaiting(null));
  }), [action, chat, offer, refresh]);

  const choose = useCallback((item: LocalItem, about: string, change?: Choice["change"]) => action("send", async () => {
    dispatch({ type: "localAdded", item: { ...item, choices: undefined } });
    setWaiting({ text: null, typing: true, before: seenIds() });
    let reply: ChatReply;
    try { reply = await chat(`about:${about}:${change ?? ""}:${item.ask}`, { text: item.ask!, about, change, find_fix: true }); }
    catch (reason) { dispatch({ type: "localAdded", item }); setWaiting(null); throw reason; }
    if ("text" in reply) { setWaiting(null); dispatch({ type: "localAdded", item: { id: `local:${++serial.current}`, kind: "answer", text: reply.text, ts: new Date().toISOString(), choices: reply.choices, ask: item.ask } }); }
    await refresh().finally(() => setWaiting(null));
  }), [action, chat, refresh]);

  // The plan whose decline reason was not passed on, and the one card that offers alerts.
  const [leftOut, setLeftOut] = useState("");
  const [nudge, setNudge] = useState("");
  const offerNudge = (planId: string, viewer: string) => {
    try {
      if (window.localStorage.getItem(`wegotchu.nudged:${viewer}`) || !canOfferAlerts(viewer)) return;
      window.localStorage.setItem(`wegotchu.nudged:${viewer}`, "1");
      setNudge(planId);
    } catch { /* Without storage it could not be offered just once, so it is not offered. */ }
  };
  const decide = useCallback((planId: string, decision: "approve" | "decline", opts?: { personId?: string; reason?: string }) => action(planId, async () => {
    const viewer = me.current?.person_id;
    const personId = opts?.personId ?? viewer;
    const reason = decision === "decline" ? opts?.reason?.trim() : undefined;
    try {
      const reply = await client.post<{ reason_left_out?: boolean } | undefined>(`/plans/${encodeURIComponent(planId)}/approve`, { person_id: personId, decision, ...(reason ? { reason } : {}) });
      if (reply?.reason_left_out) setLeftOut(planId);
    } catch (reason) {
      // Only a failed save is "couldn’t save your answer"; a failed refresh or apply is not.
      if (mounted.current && !(reason instanceof ApiError && reason.status === 409)) setFailed((current) => ({ ...current, [planId]: true }));
      throw reason;
    }
    dispatch({ type: "decided", planId, decision, personId, own: personId === viewer });
    if (decision === "approve" && viewer && personId === viewer) offerNudge(planId, viewer);
    await refresh();
  }, true), [action, client, refresh]);

  const cancel = useCallback((planId: string) => action(planId, async () => { await client.post(`/plans/${encodeURIComponent(planId)}/cancel`, {}); await refresh(); }, true), [action, client, refresh]);
  const apply = useCallback((planId: string) => action(planId, async () => { await client.post(`/plans/${encodeURIComponent(planId)}/apply`, {}); await refresh(); }, true), [action, client, refresh]);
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
  return { client, leftOut, nudge, offer, choose, conflict, waiting, findFix, dismissOffer: () => setOffer(null), state, member, people: crew, pending, failed, error, settled, send, approve: (id: string, personId?: string) => decide(id, "approve", { personId }), decline: (id: string, opts?: { reason?: string; personId?: string }) => decide(id, "decline", opts), cancel, apply, overrule, loadOlder, retry, download, thatsRight: (messageId: string) => dispatch({ type: "thatsRight", messageId }), personName };
}
