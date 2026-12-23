/// <reference types="vite/client" />

export class ApiError extends Error {
  readonly status: number;
  readonly detail: string;

  constructor(status: number, detail: string) {
    super(detail);
    this.name = "ApiError";
    this.status = status;
    this.detail = detail;
  }
}

export type ServerEvent = { event: string; data: string };
export type JoinReply = { token: string; person_id: string; admin: boolean };
export type Session = { token: boolean; person_id: string | null; admin: boolean; invites_visited?: boolean; notes_seen?: boolean; calendar_skipped?: boolean; places_visited?: boolean; understood_seen?: boolean };
type TokenStorage = Pick<Storage, "getItem" | "setItem" | "removeItem">;
type ApiOptions = {
  baseUrl?: string;
  storage?: TokenStorage | null;
  fetch?: typeof globalThis.fetch;
  onUnauthorized?: () => void;
};
const TOKEN_KEY = "wegotchu.token";
// A 401 from these means "wrong code", not "your session ended".
const UNAUTHENTICATED_PATHS = new Set(["/auth/join", "/auth/recover", "/setup", "/demo/guest"]);
// Safari and older Android WebView can cancel a save whose blob URL is revoked at once.
const DOWNLOAD_REVOKE_DELAY_MS = 30_000;

function browserStorage(): TokenStorage | null {
  try {
    return globalThis.localStorage ?? null;
  } catch {
    return null;
  }
}

function wait(delay: number, signal: AbortSignal): Promise<void> {
  return new Promise((resolve) => {
    if (signal.aborted) return resolve();
    const done = () => {
      clearTimeout(timer);
      signal.removeEventListener("abort", done);
      resolve();
    };
    const timer = setTimeout(done, delay);
    signal.addEventListener("abort", done, { once: true });
  });
}

/** The API address: VITE_API_URL when set (even empty), the dev server in a dev build, else this origin. */
export function apiBaseUrl(env: { VITE_API_URL?: string; DEV: boolean }): string {
  return (env.VITE_API_URL ?? (env.DEV ? "http://localhost:8000" : "")).replace(/\/$/, "");
}

export function createApi(options: ApiOptions = {}) {
  const baseUrl = (options.baseUrl ?? apiBaseUrl(import.meta.env)).replace(/\/$/, "");
  const storage = options.storage === undefined ? browserStorage() : options.storage;
  const requestFetch = options.fetch ?? globalThis.fetch.bind(globalThis);
  let memoryToken: string | null = null;
  let tokenLoaded = false;
  let unauthorizedNotified = false;
  let memorySession: Session | null = null;
  const sessionListeners = new Set<() => void>();

  /** Tells screen caches that whoever was signed in no longer is, or that someone else is. */
  function sessionChanged() {
    for (const listener of [...sessionListeners]) {
      try { listener(); } catch { /* A broken listener must not block sign-in or sign-out. */ }
    }
  }

  function onSessionChange(listener: () => void): () => void {
    sessionListeners.add(listener);
    return () => { sessionListeners.delete(listener); };
  }

  function token(): string | null {
    if (!tokenLoaded) {
      try {
        memoryToken = storage?.getItem(TOKEN_KEY) ?? null;
      } catch {
        // A blocked storage area still permits this tab's in-memory session.
      }
      tokenLoaded = true;
    }
    return memoryToken;
  }

  function storeToken(value: string | null) {
    memoryToken = value;
    tokenLoaded = true;
    try {
      if (value === null) storage?.removeItem(TOKEN_KEY);
      else storage?.setItem(TOKEN_KEY, value);
    } catch {
      // Private browsing and denied storage must not break joining.
    }
  }

  async function checked(response: Response, path: string): Promise<Response> {
    if (response.ok) return response;
    if (response.status === 401 && !UNAUTHENTICATED_PATHS.has(path.split("?")[0])) {
      storeToken(null);
      memorySession = null;
      try { storage?.removeItem("wegotchu.session"); } catch { /* Storage may be blocked. */ }
      sessionChanged();
      if (!unauthorizedNotified) {
        unauthorizedNotified = true;
        options.onUnauthorized?.();
      }
    }
    let detail = response.statusText || "Request failed";
    try {
      const body: unknown = await response.json();
      if (body && typeof body === "object" && "detail" in body && typeof body.detail === "string") {
        detail = body.detail;
      }
    } catch {
      // Never expose an HTML error page as a user-facing message.
    }
    throw new ApiError(response.status, detail);
  }

  async function request(path: string, init: RequestInit = {}): Promise<Response> {
    const headers = new Headers(init.headers);
    const bearer = token();
    if (bearer) headers.set("Authorization", `Bearer ${bearer}`);
    return checked(await requestFetch(`${baseUrl}${path}`, { ...init, headers }), path);
  }

  async function get<T>(path: string): Promise<T> {
    const response = await request(path);
    return response.status === 204 ? undefined as T : response.json() as Promise<T>;
  }

  async function post<T>(path: string, body: unknown): Promise<T> {
    const response = await request(path, {
      method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body),
    });
    return response.status === 204 ? undefined as T : response.json() as Promise<T>;
  }

  async function join(code: string): Promise<JoinReply> {
    const joined = await post<JoinReply>("/auth/join", { code });
    acceptSession(joined);
    unauthorizedNotified = false;
    return joined;
  }

  function acceptSession(reply: JoinReply) {
    storeToken(reply.token);
    unauthorizedNotified = false;
    memorySession = { token: true, person_id: reply.person_id, admin: reply.admin };
    try { storage?.setItem("wegotchu.session", JSON.stringify(memorySession)); } catch { /* Keep the session in this tab. */ }
    sessionChanged();
  }

  function session(): Session {
    if (!token()) return { token: false, person_id: null, admin: false };
    if (memorySession) return memorySession;
    try {
      const stored = JSON.parse(storage?.getItem("wegotchu.session") ?? "null") as Session | null;
      if (stored && typeof stored.person_id === "string" && typeof stored.admin === "boolean") memorySession = { ...stored, token: true };
    } catch { /* A missing or malformed session can be restored from /me. */ }
    return memorySession ?? { token: true, person_id: null, admin: false };
  }

  async function put<T>(path: string, body: unknown): Promise<T> {
    const response = await request(path, { method: "PUT", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) });
    return response.status === 204 ? undefined as T : response.json() as Promise<T>;
  }

  async function patch<T>(path: string, body: unknown): Promise<T> {
    const response = await request(path, { method: "PATCH", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) });
    return response.status === 204 ? undefined as T : response.json() as Promise<T>;
  }

  async function remove<T>(path: string, body?: unknown): Promise<T> {
    const response = await request(path, body === undefined ? { method: "DELETE" } : { method: "DELETE", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) });
    return response.status === 204 ? undefined as T : response.json() as Promise<T>;
  }

  async function upload<T>(personId: string, file: File): Promise<T> {
    const form = new FormData();
    form.set("person_id", personId);
    form.set("file", file);
    return (await request("/household/import-ics", { method: "POST", body: form })).json() as Promise<T>;
  }

  async function download(path: string): Promise<void> {
    const response = await request(path);
    const url = URL.createObjectURL(await response.blob());
    const anchor = document.createElement("a");
    anchor.href = url;
    const suggested = response.headers.get("Content-Disposition")?.match(/filename="?([^";]+)"?/i)?.[1];
    anchor.download = (suggested ?? path.split("?")[0].split("/").pop() ?? "calendar.ics").split(/[\\/]/).pop() || "calendar.ics";
    try {
      anchor.click();
    } catch (error) {
      URL.revokeObjectURL(url);
      throw error;
    }
    setTimeout(() => URL.revokeObjectURL(url), DOWNLOAD_REVOKE_DELAY_MS);
  }

  async function stream(path: string, onEvent: (event: ServerEvent) => void, signal: AbortSignal): Promise<void> {
    let retry = 1000;
    while (!signal.aborted) {
      let reader: ReadableStreamDefaultReader<Uint8Array> | undefined;
      const cancel = () => { void reader?.cancel().catch(() => undefined); };
      try {
        const response = await request(path, { signal, headers: { Accept: "text/event-stream" } });
        if (!response.body) throw new Error("Stream unavailable");
        reader = response.body.getReader();
        signal.addEventListener("abort", cancel, { once: true });
        if (signal.aborted) break;
        const decoder = new TextDecoder();
        let buffer = "";
        let event = "message";
        let data: string[] = [];
        function line(value: string) {
          if (value === "") {
            if (data.length) onEvent({ event, data: data.join("\n") });
            event = "message";
            data = [];
          } else if (!value.startsWith(":")) {
            const colon = value.indexOf(":");
            const field = colon < 0 ? value : value.slice(0, colon);
            const content = colon < 0 ? "" : value.slice(colon + 1).replace(/^ /, "");
            if (field === "event") event = content || "message";
            if (field === "data") data.push(content);
          }
        }
        while (!signal.aborted) {
          const chunk = await reader.read();
          buffer += chunk.done ? decoder.decode() : decoder.decode(chunk.value, { stream: true });
          let newline: RegExpExecArray | null;
          while (!signal.aborted && (newline = /\r\n|\r|\n/.exec(buffer))) {
            // A final CR may be the first half of a CRLF split over chunks.
            if (!chunk.done && newline[0] === "\r" && newline.index === buffer.length - 1) break;
            line(buffer.slice(0, newline.index));
            buffer = buffer.slice(newline.index + newline[0].length);
          }
          if (chunk.done) break;
        }
      } catch (error) {
        if (signal.aborted || error instanceof ApiError && error.status === 401) return;
      } finally {
        signal.removeEventListener("abort", cancel);
        if (reader) {
          try { await reader.cancel(); } catch { /* The connection may already be closed. */ }
          reader.releaseLock();
        }
      }
      if (signal.aborted) return;
      await wait(retry, signal);
      retry = Math.min(retry * 2, 15000);
    }
  }

  /** Revokes this device's token on the server, then forgets it here even if the server can't be reached. */
  async function signOut(): Promise<void> {
    try {
      if (token()) await post("/auth/logout", {});
    } finally {
      storeToken(null);
      memorySession = null;
      try { storage?.removeItem("wegotchu.session"); } catch { /* Storage may be blocked. */ }
      sessionChanged();
    }
  }

  return { join, get, post, put, patch, remove, upload, download, stream, token, session, acceptSession, signOut, onSessionChange };
}

export type Api = ReturnType<typeof createApi>;
let unauthorizedHandler: (() => void) | undefined;
export function setUnauthorizedHandler(handler: (() => void) | undefined) {
  unauthorizedHandler = handler;
}
const api = createApi({ onUnauthorized: () => unauthorizedHandler?.() });
export default api;
