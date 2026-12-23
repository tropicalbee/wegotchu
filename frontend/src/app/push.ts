import { useCallback, useEffect, useState } from "react";
import type { Api } from "./api";
import { message } from "./useOnboarding";

export type AlertState = "loading" | "off" | "on" | "blocked" | "insecure" | "ios" | "unsupported";
// Whose alerts this browser carries, so another person signing in here is not opted in.
const OWNER = "wegotchu.alerts";

export const ALERT_LINES: Record<AlertState, string> = {
  loading: "",
  off: "Get a nudge when someone needs your answer.",
  on: "On for this device.",
  blocked: "Your browser blocks alerts for this page. Allow them in its settings.",
  insecure: "Alerts need the secure address of wegotchu. Ask the person who set it up.",
  ios: "On an iPhone, first add wegotchu to your home screen: Share, then Add to Home Screen.",
  unsupported: "This browser can’t show alerts.",
};

const me = (client: Api) => client.session?.().person_id ?? "";
function owner(): string | null {
  try { return window.localStorage.getItem(OWNER); } catch { return null; }
}

/** What this device allows, without asking anything. */
export function alertSupport(): "off" | "blocked" | "insecure" | "ios" | "unsupported" {
  if (!window.isSecureContext) return "insecure";
  const apple = /iPhone|iPad|iPod/.test(navigator.userAgent) || (/Macintosh/.test(navigator.userAgent) && navigator.maxTouchPoints > 1);
  const installed = (navigator as { standalone?: boolean }).standalone || window.matchMedia?.("(display-mode: standalone)").matches;
  if (apple && !installed) return "ios";
  if (!("serviceWorker" in navigator) || !("PushManager" in window) || !("Notification" in window)) return "unsupported";
  return Notification.permission === "denied" ? "blocked" : "off";
}

/** Alerts could be turned on here and are not on for this person. */
export const canOfferAlerts = (personId: string) => alertSupport() === "off" && !(Notification.permission === "granted" && owner() === personId);

const bytes = (key: string) => Uint8Array.from(atob(key.replace(/-/g, "+").replace(/_/g, "/")), (char) => char.charCodeAt(0));

async function subscription(): Promise<PushSubscription | null> {
  const worker = await navigator.serviceWorker.getRegistration("/");
  return (await worker?.pushManager.getSubscription()) ?? null;
}
async function save(client: Api, found: PushSubscription) {
  const { endpoint, keys } = found.toJSON();
  await client.put("/me/push", { endpoint, keys });
}

/** Call straight from a tap: the permission question has to come first. */
export async function turnOnAlerts(client: Api): Promise<AlertState> {
  const answer = await Notification.requestPermission();
  if (answer !== "granted") return answer === "denied" ? "blocked" : "off";
  const { public_key } = await client.get<{ public_key: string }>("/me/push");
  await navigator.serviceWorker.register("/sw.js");
  const worker = await navigator.serviceWorker.ready;
  const found = (await worker.pushManager.getSubscription()) ?? await worker.pushManager.subscribe({ userVisibleOnly: true, applicationServerKey: bytes(public_key) });
  await save(client, found);
  try { window.localStorage.setItem(OWNER, me(client)); } catch { /* Storage may be blocked. */ }
  return "on";
}

async function turnOff(client: Api): Promise<AlertState> {
  const found = await subscription();
  if (found) {
    await client.remove("/me/push", { endpoint: found.endpoint });
    await found.unsubscribe();
  }
  try { window.localStorage.removeItem(OWNER); } catch { /* Storage may be blocked. */ }
  return "off";
}

export function useAlerts(client: Api) {
  const [state, setState] = useState<AlertState>("loading");
  const [pending, setPending] = useState(false);
  const [error, setError] = useState("");
  useEffect(() => {
    let live = true;
    const support = alertSupport();
    if (support !== "off" || Notification.permission !== "granted" || owner() !== me(client)) { setState(support); return; }
    void subscription().then(async (found) => {
      if (live) setState(found ? "on" : "off");
      // The server forgets the address when a session ends, so it is told again.
      if (found) await save(client, found);
    }).catch(() => { if (live) setState((now) => now === "loading" ? "off" : now); });
    return () => { live = false; };
  }, [client]);
  const toggle = useCallback(async () => {
    setPending(true);
    setError("");
    try { setState(await (state === "on" ? turnOff(client) : turnOnAlerts(client))); }
    catch (reason) { setError(message(reason)); }
    finally { setPending(false); }
  }, [client, state]);
  return { state, pending, error, toggle };
}
