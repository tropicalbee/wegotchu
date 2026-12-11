import { useCallback, useEffect, useRef, useState } from "react";
import { ApiError } from "./api";

export const CONNECTION_ERROR = "Can't reach wegotchu. Check your connection.";
export function message(error: unknown) { return error instanceof ApiError ? error.detail : CONNECTION_ERROR; }
export type HookStatus = "loading" | "ready" | "error" | "offline";

export function useOnboarding<T>(load: () => Promise<T>) {
  const [data, setData] = useState<T | null>(null);
  const [status, setStatus] = useState<HookStatus>("loading");
  const [pending, setPending] = useState<Record<string, boolean>>({});
  const [errors, setErrors] = useState<Record<string, string>>({});
  const [online, setOnline] = useState(() => navigator.onLine !== false);
  const active = useRef(new Set<string>());
  const mounted = useRef(true);
  const loading = useRef<Promise<T> | null>(null);
  const retry = useCallback(async () => {
    setStatus("loading");
    const flight = loading.current ?? Promise.resolve().then(load);
    loading.current = flight;
    try { const value = await flight; if (mounted.current) { setData(value); setErrors((old) => ({ ...old, load: "" })); setStatus(navigator.onLine === false ? "offline" : "ready"); } }
    catch (error) { if (mounted.current) { setErrors({ load: message(error) }); setStatus(navigator.onLine === false ? "offline" : "error"); } }
    finally { if (loading.current === flight) loading.current = null; }
  }, [load]);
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
