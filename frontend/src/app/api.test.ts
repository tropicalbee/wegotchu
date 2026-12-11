import { afterEach, describe, expect, it, vi } from "vitest";
import { ApiError, createApi } from "./api";

function storage(value: string | null = "wgt_test") {
  let current = value;
  return {
    getItem: vi.fn(() => current),
    setItem: vi.fn((_key: string, next: string) => { current = next; }),
    removeItem: vi.fn(() => { current = null; }),
  };
}
function json(body: unknown, status = 200, statusText = "") {
  return new Response(JSON.stringify(body), { status, statusText, headers: { "Content-Type": "application/json" } });
}
function frames(chunks: string[]) {
  return new Response(new ReadableStream<Uint8Array>({
    start(controller) {
      for (const chunk of chunks) controller.enqueue(new TextEncoder().encode(chunk));
      controller.close();
    },
  }), { headers: { "Content-Type": "text/event-stream" } });
}
afterEach(() => {
  vi.useRealTimers();
  vi.unstubAllGlobals();
});

describe("API authenticated requests", () => {
  it("sends bearer headers for join, GET, POST, stream and download and stores the joined token", async () => {
    const saved = storage();
    const controller = new AbortController();
    const fetcher = vi.fn<typeof fetch>()
      .mockResolvedValueOnce(json({ token: "wgt_joined", person_id: "william", admin: false }))
      .mockResolvedValueOnce(json({ person_id: "william" }))
      .mockResolvedValueOnce(json({ ok: true }))
      .mockResolvedValueOnce(frames(["data: ready\n\n"]))
      .mockResolvedValueOnce(new Response("BEGIN:VCALENDAR", { headers: { "Content-Type": "text/calendar" } }));
    const createObjectURL = vi.fn(() => "blob:calendar");
    const revokeObjectURL = vi.fn();
    vi.stubGlobal("URL", Object.assign(class extends URL {}, { createObjectURL, revokeObjectURL }));
    const clicked = vi.spyOn(HTMLAnchorElement.prototype, "click").mockImplementation(() => {});
    const api = createApi({ baseUrl: "https://example.test", storage: saved, fetch: fetcher });
    expect(await api.join("invite")).toEqual({ token: "wgt_joined", person_id: "william", admin: false });
    expect(saved.setItem).toHaveBeenCalledWith("wegotchu.token", "wgt_joined");
    await api.get("/me");
    await api.post("/chat", { text: "thanks" });
    await api.stream("/me/events", () => controller.abort(), controller.signal);
    await api.download("/export/william.ics");
    for (const [index, [, init]] of fetcher.mock.calls.entries()) {
      expect(new Headers(init?.headers).get("Authorization")).toBe(index === 0 ? "Bearer wgt_test" : "Bearer wgt_joined");
    }
    expect(fetcher.mock.calls[2][1]?.body).toBe(JSON.stringify({ text: "thanks" }));
    expect(clicked).toHaveBeenCalledOnce();
    expect(createObjectURL).toHaveBeenCalledOnce();
    expect(revokeObjectURL).toHaveBeenCalledWith("blob:calendar");
  });

  it("clears a 401 token and notifies once even when removing storage is denied", async () => {
    const saved = storage();
    saved.removeItem.mockImplementation(() => { throw new Error("blocked"); });
    const unauthorized = vi.fn();
    const fetcher = vi.fn<typeof fetch>().mockImplementation(async () => json({ detail: "unauthenticated" }, 401));
    const api = createApi({ storage: saved, fetch: fetcher, onUnauthorized: unauthorized });
    for (let attempt = 0; attempt < 2; attempt++) await expect(api.get("/me")).rejects.toMatchObject({ status: 401, detail: "unauthenticated" });
    expect(api.token()).toBeNull();
    expect(unauthorized).toHaveBeenCalledOnce();
    expect(new Headers(fetcher.mock.calls[1][1]?.headers).has("Authorization")).toBe(false);
  });

  it("uses a private tab's in-memory token when every storage operation throws", async () => {
    const saved = { getItem() { throw new Error("blocked"); }, setItem() { throw new Error("blocked"); }, removeItem() { throw new Error("blocked"); } };
    const fetcher = vi.fn<typeof fetch>().mockResolvedValueOnce(json({ token: "wgt_memory", person_id: "emma", admin: false })).mockResolvedValueOnce(json({ ok: true }));
    const api = createApi({ storage: saved, fetch: fetcher });
    await api.join("invite");
    await api.get("/me");
    expect(api.token()).toBe("wgt_memory");
    expect(new Headers(fetcher.mock.calls[1][1]?.headers).get("Authorization")).toBe("Bearer wgt_memory");
  });

  it("keeps a newly joined token when writes fail but reads return the previous token", async () => {
    const saved = storage("wgt_previous");
    saved.setItem.mockImplementation(() => { throw new Error("quota exceeded"); });
    const fetcher = vi.fn<typeof fetch>().mockResolvedValueOnce(json({ token: "wgt_new", person_id: "sarah", admin: true })).mockResolvedValueOnce(json({ ok: true }));
    const api = createApi({ storage: saved, fetch: fetcher });
    await api.join("invite");
    await api.get("/me");
    expect(api.token()).toBe("wgt_new");
    expect(new Headers(fetcher.mock.calls[1][1]?.headers).get("Authorization")).toBe("Bearer wgt_new");
  });

  it("takes error detail only from JSON and never displays raw HTML", async () => {
    const fetcher = vi.fn<typeof fetch>().mockResolvedValueOnce(json({ detail: "too many requests" }, 429)).mockResolvedValueOnce(new Response("<html>private failure</html>", { status: 502, statusText: "Bad Gateway" }));
    const api = createApi({ storage: null, fetch: fetcher });
    await expect(api.post("/chat", {})).rejects.toMatchObject({ status: 429, detail: "too many requests" });
    try {
      await api.get("/me");
      throw new Error("request unexpectedly succeeded");
    } catch (error) {
      expect(error).toBeInstanceOf(ApiError);
      expect((error as ApiError).detail).toBe("Bad Gateway");
    }
  });
});

describe("SSE", () => {
  it("parses split chunks, comments, CRLF splits and several events per chunk", async () => {
    const controller = new AbortController();
    const events: { event: string; data: string }[] = [];
    const api = createApi({ storage: storage(), fetch: vi.fn<typeof fetch>().mockResolvedValue(frames([
      ": heartbeat\r", "\nevent: run_updated\r\ndata: {\"run_", "id\":\"a\"}\r\n\r", "\ndata: first\ndata: second\n\nevent: done\ndata: final\n\n",
    ])) });
    await api.stream("/me/events", (event) => {
      events.push(event);
      if (events.length === 3) controller.abort();
    }, controller.signal);
    expect(events).toEqual([
      { event: "run_updated", data: '{"run_id":"a"}' },
      { event: "message", data: "first\nsecond" },
      { event: "done", data: "final" },
    ]);
  });

  it("reconnects on drops at 1, 2, 4, 8 then 15 seconds and stops on abort", async () => {
    vi.useFakeTimers();
    const controller = new AbortController();
    const fetcher = vi.fn<typeof fetch>().mockImplementation(async () => frames([]));
    const api = createApi({ storage: storage(), fetch: fetcher });
    const stream = api.stream("/me/events", () => {}, controller.signal);
    await vi.advanceTimersByTimeAsync(0);
    expect(fetcher).toHaveBeenCalledTimes(1);
    for (const [index, delay] of [1000, 2000, 4000, 8000, 15000, 15000].entries()) {
      await vi.advanceTimersByTimeAsync(delay - 1);
      expect(fetcher).toHaveBeenCalledTimes(index + 1);
      await vi.advanceTimersByTimeAsync(1);
      expect(fetcher).toHaveBeenCalledTimes(index + 2);
    }
    controller.abort();
    await stream;
    await vi.advanceTimersByTimeAsync(60000);
    expect(fetcher).toHaveBeenCalledTimes(7);
  });

  it("stops a blocked body read on abort and never reconnects after a 401", async () => {
    const cancel = vi.fn();
    const controller = new AbortController();
    const fetcher = vi.fn<typeof fetch>().mockResolvedValue(new Response(new ReadableStream({ cancel })));
    const api = createApi({ storage: storage(), fetch: fetcher });
    const stream = api.stream("/me/events", () => {}, controller.signal);
    await Promise.resolve(); await Promise.resolve(); await Promise.resolve();
    controller.abort();
    await stream;
    expect(cancel).toHaveBeenCalledOnce();
    expect(fetcher).toHaveBeenCalledOnce();
    const unauthorized = vi.fn();
    const deniedFetch = vi.fn<typeof fetch>().mockResolvedValue(json({ detail: "unauthenticated" }, 401));
    const denied = createApi({ storage: storage(), fetch: deniedFetch, onUnauthorized: unauthorized });
    await denied.stream("/me/events", () => {}, new AbortController().signal);
    expect(deniedFetch).toHaveBeenCalledOnce();
    expect(unauthorized).toHaveBeenCalledOnce();
    expect(denied.token()).toBeNull();
  });
});
