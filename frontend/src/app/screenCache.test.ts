import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { createApi, type Api } from "./api";
import { clear, invalidate, load, peek, prefetch, register, store } from "./screenCache";

const fakeClient = () => ({}) as Api;
const deferred = <T>() => {
  let resolve!: (value: T) => void;
  let reject!: (reason: unknown) => void;
  const promise = new Promise<T>((ok, no) => { resolve = ok; reject = no; });
  return { promise, resolve, reject };
};

beforeEach(() => { vi.useFakeTimers(); });
afterEach(() => { vi.useRealTimers(); vi.restoreAllMocks(); });

describe("screenCache", () => {
  it("calls the loader once for two concurrent loads of one key", async () => {
    const client = fakeClient();
    const gate = deferred<string>();
    const loader = vi.fn(() => gate.promise);
    const first = load(client, "settings", loader);
    const second = load(client, "settings", loader);
    gate.resolve("Priya");
    expect(await first).toBe("Priya");
    expect(await second).toBe("Priya");
    expect(loader).toHaveBeenCalledTimes(1);
    expect(peek(client, "settings")).toBe("Priya");
  });

  it("keeps the old value when a later load fails", async () => {
    const client = fakeClient();
    store(client, "notes", "Kofi's note");
    await expect(load(client, "notes", () => Promise.reject(new Error("offline")))).rejects.toThrow("offline");
    expect(peek(client, "notes")).toBe("Kofi's note");
  });

  it("returns undefined for a key nothing has stored", () => {
    expect(peek(fakeClient(), "settings")).toBeUndefined();
  });

  it("prefetch skips a key stored under 30 seconds ago and loads a stale one", async () => {
    const client = fakeClient();
    const loader = vi.fn(async () => "fresh");
    register("prefetch-test", loader);
    store(client, "prefetch-test", "cached");
    prefetch(client, ["prefetch-test"]);
    await vi.advanceTimersByTimeAsync(500);
    expect(loader).not.toHaveBeenCalled();
    await vi.advanceTimersByTimeAsync(30_001);
    prefetch(client, ["prefetch-test"]);
    await vi.advanceTimersByTimeAsync(500);
    expect(loader).toHaveBeenCalledTimes(1);
    expect(peek(client, "prefetch-test")).toBe("fresh");
  });

  it("prefetch ignores unknown keys and swallows a rejecting loader", async () => {
    const client = fakeClient();
    register("prefetch-boom", () => Promise.reject(new Error("down")));
    expect(() => prefetch(client, ["no-such-key", "prefetch-boom"])).not.toThrow();
    await vi.advanceTimersByTimeAsync(500);
    expect(peek(client, "prefetch-boom")).toBeUndefined();
  });

  it("prefetch does not start a second load for a key already in flight", async () => {
    const client = fakeClient();
    const gate = deferred<string>();
    const loader = vi.fn(() => gate.promise);
    register("prefetch-flight", loader);
    void load(client, "prefetch-flight", loader);
    prefetch(client, ["prefetch-flight"]);
    await vi.advanceTimersByTimeAsync(500);
    expect(loader).toHaveBeenCalledTimes(1);
    gate.resolve("done");
  });

  it("does not store a load that finishes after clear, but still returns it", async () => {
    const client = fakeClient();
    const gate = deferred<string>();
    const pending = load(client, "settings", () => gate.promise);
    clear(client);
    gate.resolve("Priya's data");
    expect(await pending).toBe("Priya's data");
    expect(peek(client, "settings")).toBeUndefined();
  });

  it("does not store a load that finishes after invalidate", async () => {
    const client = fakeClient();
    const gate = deferred<string>();
    const pending = load(client, "family", () => gate.promise);
    invalidate(client, "family");
    gate.resolve("Kofi");
    await pending;
    expect(peek(client, "family")).toBeUndefined();
  });

  it("invalidate drops a stored entry", () => {
    const client = fakeClient();
    store(client, "covered", 1);
    invalidate(client, "covered");
    expect(peek(client, "covered")).toBeUndefined();
  });

  it("evicts the oldest entry past 50", () => {
    const client = fakeClient();
    for (let i = 0; i < 51; i += 1) {
      vi.advanceTimersByTime(5);
      store(client, `key-${i}`, i);
    }
    expect(peek(client, "key-0")).toBeUndefined();
    expect(peek(client, "key-1")).toBe(1);
    expect(peek(client, "key-50")).toBe(50);
  });

  it("keeps a separate cache per client", () => {
    const a = fakeClient();
    const b = fakeClient();
    store(a, "settings", "Priya");
    expect(peek(b, "settings")).toBeUndefined();
  });
});

function memoryStorage() {
  const map = new Map<string, string>();
  return { getItem: (k: string) => map.get(k) ?? null, setItem: (k: string, v: string) => { map.set(k, v); }, removeItem: (k: string) => { map.delete(k); } };
}
function apiWith(fetcher: (url: string) => Response) {
  return createApi({ baseUrl: "http://test", storage: memoryStorage(), fetch: (async (url: string) => fetcher(String(url))) as unknown as typeof fetch });
}
const ok = () => new Response("{}", { status: 200, headers: { "Content-Type": "application/json" } });
const join = { token: "t-priya", person_id: "priya", admin: false };

describe("screenCache privacy", () => {
  it("is empty after signOut", async () => {
    const client = apiWith(ok);
    client.acceptSession(join);
    store(client, "settings", { name: "Priya" });
    expect(peek(client, "settings")).toEqual({ name: "Priya" });
    await client.signOut();
    expect(peek(client, "settings")).toBeUndefined();
  });

  it("is empty after a 401 on a non-auth path", async () => {
    const client = apiWith((url) => url.endsWith("/me") ? new Response(JSON.stringify({ detail: "Sign in again" }), { status: 401 }) : ok());
    client.acceptSession(join);
    store(client, "settings", { name: "Priya" });
    await expect(client.get("/me")).rejects.toThrow("Sign in again");
    expect(peek(client, "settings")).toBeUndefined();
  });

  it("keeps the cache on a 401 from a wrong join code", async () => {
    const client = apiWith(() => new Response(JSON.stringify({ detail: "Wrong code" }), { status: 401 }));
    store(client, "settings", { name: "Priya" });
    await expect(client.join("nope")).rejects.toThrow("Wrong code");
    expect(peek(client, "settings")).toEqual({ name: "Priya" });
  });

  it("is empty after another member's session is accepted", () => {
    const client = apiWith(ok);
    client.acceptSession(join);
    store(client, "settings", { name: "Priya" });
    client.acceptSession({ token: "t-kofi", person_id: "kofi", admin: false });
    expect(peek(client, "settings")).toBeUndefined();
  });
});

describe("screenCache storage", () => {
  it("never writes to localStorage or sessionStorage", async () => {
    vi.useRealTimers();
    const local = vi.spyOn(Storage.prototype, "setItem");
    const client = fakeClient();
    register("storage-test", async () => "Kofi's private title");
    await load(client, "storage-test", async () => "Kofi's private title");
    store(client, "storage-test", "Kofi's private title");
    prefetch(client, ["storage-test"]);
    await new Promise((resolve) => setTimeout(resolve, 300));
    clear(client);
    expect(local).not.toHaveBeenCalled();
  });
});
