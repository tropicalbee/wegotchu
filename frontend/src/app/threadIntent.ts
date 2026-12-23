import { useEffect, useRef, useState } from "react";
import api, { type Api } from "./api";
import { navigate } from "./navigation";

type Intent = { plan: string } | { say: string };
// Memory only: a message to the family never goes into the URL or storage.
let waiting: Intent | null = null;
const listeners = new Set<() => void>();
const wired = new WeakSet<Api>();

/** Ask the thread to show a plan or to start a message, from any screen. */
export function sendToThread(intent: Intent, client: Api = api): void {
  // One member's waiting message must not greet the next. Test stubs have no session events.
  if (!wired.has(client)) {
    wired.add(client);
    client.onSessionChange?.(() => { waiting = null; });
  }
  waiting = intent;
  if (window.location.pathname !== "/app") navigate("/app");
  listeners.forEach((wake) => wake());
}

/** Hands each intent of one kind over once, to a mounted thread or the next one to mount. */
export function useThreadIntent(kind: "plan" | "say", handler: (value: string) => void): void {
  const [woken, setWoken] = useState(0);
  const latest = useRef(handler);
  latest.current = handler;
  useEffect(() => {
    const wake = () => setWoken((count) => count + 1);
    listeners.add(wake);
    return () => { listeners.delete(wake); };
  }, []);
  // In an effect, so the sheet that asked has closed before the thread moves focus or scrolls.
  useEffect(() => {
    const value = (waiting as Partial<Record<"plan" | "say", string>> | null)?.[kind];
    if (value === undefined) return;
    waiting = null;
    latest.current(value);
  }, [kind, woken]);
}
