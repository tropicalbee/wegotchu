import { useCallback, useEffect, useRef, useState, type SetStateAction } from "react";
import { ApiError, type Api } from "./api";
import { invalidate, load as cachedLoad, peek, store } from "./screenCache";

export const CONNECTION_ERROR = "Can't reach wegotchu. Check your connection.";
export function message(error: unknown) {
  if (!(error instanceof ApiError)) return CONNECTION_ERROR;
  return error.detail === "a run is already in progress" ? "wegotchu is working on a fix. Try again in a minute." : error.detail;
}
export type HookStatus = "loading" | "ready" | "error" | "offline";

/**
 * With `options`, the screen's last good data shows in the first render and is refreshed behind it;
 * a failed refresh keeps the data. Without options the screen always starts empty.
 */
export function useOnboarding<T>(load: () => Promise<T>, options?: { key: string; client: Api }) {
  const client = options?.client;
  const key = options?.key;
  const [data, setDataState] = useState<T | null>(() => client && key ? peek<T>(client, key) ?? null : null);
  const [status, setStatus] = useState<HookStatus>(() => data === null ? "loading" : "ready");
  const dataRef = useRef<T | null>(data);
  const loading = useRef<Promise<T> | null>(null);
  const latest = useRef<Promise<T> | null>(null);
  const setData = useCallback((next: SetStateAction<T | null>) => {
    const value = typeof next === "function" ? (next as (old: T | null) => T | null)(dataRef.current) : next;
    const had = dataRef.current !== null;
    dataRef.current = value;
    setDataState(value);
    if (value === null) return;
    // A load already under way is older than what was just saved, here and in the screen cache.
    // With nothing loaded yet, that load is still needed for everything else.
    if (had && loading.current) { loading.current = latest.current = null; setStatus(navigator.onLine === false ? "offline" : "ready"); }
    if (client && key) { if (had) invalidate(client, key); store(client, key, value); }
  }, [client, key]);
  const [pending, setPending] = useState<Record<string, boolean>>({});
  const [errors, setErrors] = useState<Record<string, string>>({});
  const [online, setOnline] = useState(() => navigator.onLine !== false);
  const active = useRef(new Set<string>());
  const mounted = useRef(true);
  const retry = useCallback(async () => {
    // A reload from an action must not join a load that began before its save.
    if (active.current.size) { if (client && key) invalidate(client, key); loading.current = null; }
    const seeded = client && key && dataRef.current !== null;
    if (!seeded) setStatus("loading");
    const flight = loading.current ?? Promise.resolve().then(() => client && key ? cachedLoad(client, key, () => load()) : load());
    loading.current = latest.current = flight;
    try { const value = await flight; if (mounted.current && latest.current === flight) { dataRef.current = value; setDataState(value); setErrors((old) => ({ ...old, load: "" })); setStatus(navigator.onLine === false ? "offline" : "ready"); } }
    catch (error) { if (mounted.current && latest.current === flight) { setErrors({ load: message(error) }); setStatus(navigator.onLine === false ? "offline" : seeded ? "ready" : "error"); } }
    finally { if (loading.current === flight) loading.current = null; }
  }, [load, client, key]);
  useEffect(() => { mounted.current = true; void retry(); return () => { mounted.current = false; }; }, [retry]);
  useEffect(() => {
    const connected = () => { setOnline(true); setStatus(data ? "ready" : "error"); };
    const disconnected = () => { setOnline(false); setStatus("offline"); };
    window.addEventListener("online", connected); window.addEventListener("offline", disconnected);
    return () => { window.removeEventListener("online", connected); window.removeEventListener("offline", disconnected); };
  }, [data]);
  async function action<R>(key: string, run: () => Promise<R>): Promise<R | undefined> {
    if (active.current.has(key)) return;
    active.current.add(key); setPending((old) => ({ ...old, [key]: true })); setErrors((old) => ({ ...old, [key]: "" }));
    try { return await run(); }
    catch (error) { setErrors((old) => ({ ...old, [key]: message(error) })); return undefined; }
    finally { active.current.delete(key); setPending((old) => ({ ...old, [key]: false })); }
  }
  return { status, data, pending, errors, retry, action, setData, setErrors, online };
}
