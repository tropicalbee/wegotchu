import type { Api } from "./api";

/** Called with nothing on each member event, or with the reason if the stream itself fails. */
type Listener = (failure?: unknown) => void;
const streams = new WeakMap<Api, { listeners: Set<Listener>; abort: AbortController }>();

/** All listeners of one client share one `/me/events` stream; the last to leave closes it. */
export function onMemberEvents(client: Api, listener: Listener): () => void {
  let shared = streams.get(client);
  if (!shared) {
    const made = { listeners: new Set<Listener>(), abort: new AbortController() };
    streams.set(client, made);
    shared = made;
    const tell = (failure?: unknown) => made.listeners.forEach((each) => each(failure));
    new Promise((resolve) => resolve(client.stream("/me/events", () => tell(), made.abort.signal)))
      .catch((reason) => { if (!made.abort.signal.aborted) tell(reason); })
      // An ended stream is forgotten, so the next listener opens a fresh one.
      .finally(() => { if (streams.get(client) === made) streams.delete(client); });
  }
  const mine = shared;
  mine.listeners.add(listener);
  // A locked phone misses events, so becoming visible counts as one.
  const shown = () => { if (document.visibilityState === "visible") listener(); };
  document.addEventListener("visibilitychange", shown);
  return () => {
    document.removeEventListener("visibilitychange", shown);
    if (!mine.listeners.delete(listener) || mine.listeners.size) return;
    mine.abort.abort();
    if (streams.get(client) === mine) streams.delete(client);
  };
}
