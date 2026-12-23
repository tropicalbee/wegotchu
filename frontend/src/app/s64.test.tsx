import { act, cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { useEffect } from "react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import App from "../App";
import api, { ApiError, createApi, type Api } from "./api";
import { Notes } from "./Notes";
import { Fixes } from "./Fixes";
import { Sidebar } from "./LaptopShell";
import { peek } from "./screenCache";
import { Settings } from "./Settings";
import { Thread } from "./Thread";
import { useOnboarding, type HookStatus } from "./useOnboarding";
import { WhoCovered } from "./WhoCovered";

const SEED = ["Sarah", "William", "Ellie", "Emma", "Sophie"];
const noSeed = () => { for (const name of SEED) expect(document.body.textContent ?? "").not.toContain(name); };

beforeEach(() => { window.sessionStorage.clear(); window.localStorage.clear(); });
afterEach(() => { cleanup(); vi.restoreAllMocks(); });

type World = { name: string; fail: boolean; threadItems: unknown[]; older: unknown[]; calls: Record<string, number> };
const newWorld = (): World => ({ name: "Priya", fail: false, threadItems: [], older: [], calls: {} });

/** Answers every route Settings, Fixes, the thread and the sidebar read. */
function answer(world: World, path: string): unknown {
  const base = path.split("?")[0];
  world.calls[base] = (world.calls[base] ?? 0) + 1;
  if (world.fail && base !== "/thread" && base !== "/me/inbox") throw new ApiError(500, "Server down");
  switch (base) {
    case "/me": return { person_id: "priya", name: world.name, admin: false, household_name: "The Patels" };
    case "/household/graph": return { nodes: [{ data: { id: "priya", name: world.name, type: "Person", role: "Parent" } }], edges: [] };
    case "/me/calendar-link": return { connected: false, host: null, last_synced_at: null, last_error: null };
    case "/me/commitments": return { commitments: [] };
    case "/me/notes": return { notes: [] };
    case "/google/status": return { configured: false, connected: false };
    case "/me/devices": return [{ id: "d1", created_at: "2026-12-15T09:00:00Z", last_used_at: "2026-12-15T09:00:00Z", current: true }];
    case "/ledger": return { day: "2026-12-15", window_days: 30, half_life_days: 14, people: [{ person_id: "priya", name: world.name, load: 1, covered: 1, total: 2, overloaded: false }], history: [] };
    case "/me/inbox": return { items: [], running_run_id: null };
    case "/thread": return path.includes("before=") ? { items: world.older, next_before: null } : { items: world.threadItems, next_before: world.older.length ? "b1" : null };
    default: throw new Error(`Unexpected route ${path}`);
  }
}

function client(world: World) {
  const get = vi.fn(async (path: string) => answer(world, path));
  let onEvent: (() => void) | null = null;
  const stub = {
    token: () => "token", session: () => ({ token: true, person_id: "priya", admin: false }),
    get, post: vi.fn(async () => ({})), put: vi.fn(async () => ({})), remove: vi.fn(async () => ({})),
    stream: vi.fn(async (_p: string, cb: () => void, signal: AbortSignal) => { onEvent = cb; await new Promise<void>((r) => signal.addEventListener("abort", () => r(), { once: true })); }),
    download: vi.fn(),
  };
  return { api: stub as unknown as Api, get, fire: () => onEvent?.() };
}
const message = (id: string, text: string, ts: string) => ({ kind: "message", id, person_id: "kofi", name: "Kofi", text, ts });

describe("S64 Settings", () => {
  it("shows a status skeleton and no Loading text on a first mount, then the data", async () => {
    const { api } = client(newWorld());
    render(<Settings client={api} />);
    const skeleton = screen.getByRole("status", { name: "Loading your settings" });
    expect(skeleton.getAttribute("aria-busy")).toBe("true");
    expect(screen.queryByText(/Loading/)).toBeNull();
    await screen.findByText("Priya");
    expect(screen.queryByRole("status", { name: "Loading your settings" })).toBeNull();
    noSeed();
  });

  it("draws the groups in the first render of a second mount, then shows updated data", async () => {
    const world = newWorld();
    const { api } = client(world);
    const first = render(<Settings client={api} />);
    await screen.findByText("Priya");
    first.unmount();
    world.name = "Priya Nair";
    render(<Settings client={api} />);
    expect(screen.queryByRole("status", { name: "Loading your settings" })).toBeNull();
    expect(screen.getByText("Priya")).toBeTruthy();
    expect(screen.getByRole("heading", { name: "Your calendar" })).toBeTruthy();
    await screen.findByText("Priya Nair");
    noSeed();
  });

  it("keeps the data and shows no Retry screen when the background refresh fails", async () => {
    const world = newWorld();
    const { api, get } = client(world);
    const first = render(<Settings client={api} />);
    await screen.findByText("Priya");
    first.unmount();
    world.fail = true;
    const before = get.mock.calls.length;
    render(<Settings client={api} />);
    await waitFor(() => expect(get.mock.calls.length).toBeGreaterThan(before + 3));
    await act(async () => { await new Promise((resolve) => setTimeout(resolve, 30)); });
    expect(screen.getByText("Priya")).toBeTruthy();
    expect(screen.queryByRole("button", { name: "Retry" })).toBeNull();
    expect(screen.queryByRole("alert")).toBeNull();
    noSeed();
  });

  it("still shows the Retry screen when there is no data to keep", async () => {
    const world = newWorld();
    world.fail = true;
    const { api } = client(world);
    render(<Settings client={api} />);
    await screen.findByRole("button", { name: "Retry" });
    noSeed();
  });
});

describe("S64 privacy across members", () => {
  it("shows a skeleton, not the earlier member's data, after another member joins this client", async () => {
    const world = newWorld();
    let gate: Promise<void> = Promise.resolve();
    const real = createApi({
      baseUrl: "http://test",
      storage: null,
      fetch: (async (url: string) => {
        await gate;
        const reply = answer(world, String(url).replace("http://test", ""));
        return new Response(JSON.stringify(reply), { status: 200, headers: { "Content-Type": "application/json" } });
      }) as unknown as typeof fetch,
    });
    real.acceptSession({ token: "t-priya", person_id: "priya", admin: false });
    const first = render(<Settings client={real} />);
    await screen.findByText("Priya");
    expect(peek(real, "settings")).toBeDefined();
    first.unmount();
    world.name = "Kofi";
    let release!: () => void;
    gate = new Promise<void>((resolve) => { release = resolve; });
    real.acceptSession({ token: "t-kofi", person_id: "kofi", admin: false });
    expect(peek(real, "settings")).toBeUndefined();
    render(<Settings client={real} />);
    expect(screen.getByRole("status", { name: "Loading your settings" })).toBeTruthy();
    expect(document.body.textContent).not.toContain("Priya");
    release();
    await screen.findByText("Kofi");
    expect(document.body.textContent).not.toContain("Priya");
    noSeed();
  });
});

describe("S64 Thread", () => {
  it("draws the cached first page in the first render of a second mount", async () => {
    const world = newWorld();
    world.threadItems = [message("m1", "Pickup is at five", "2026-12-15T10:00:00Z")];
    const { api } = client(world);
    const first = render(<Thread client={api} />);
    await screen.findByText("Pickup is at five");
    first.unmount();
    world.threadItems = [message("m1", "Pickup is at five", "2026-12-15T10:00:00Z"), message("m2", "Running late", "2026-12-15T10:05:00Z")];
    render(<Thread client={api} />);
    expect(screen.getByText("Pickup is at five")).toBeTruthy();
    expect(screen.queryByRole("status", { name: "Loading family thread" })).toBeNull();
    await screen.findByText("Running late");
    noSeed();
  });

  it("does not write an older page or a refresh made after paging over the cached first page", async () => {
    const world = newWorld();
    world.threadItems = [message("m2", "Second message", "2026-12-15T10:05:00Z")];
    world.older = [message("m1", "Ancient history", "2026-12-14T10:00:00Z")];
    const { api, fire } = client(world);
    const first = render(<Thread client={api} />);
    await screen.findByText("Second message");
    fireEvent.click(await screen.findByRole("button", { name: "Earlier messages" }));
    await screen.findByText("Ancient history");
    world.threadItems = [message("m2", "Second message", "2026-12-15T10:05:00Z"), message("m3", "Brand new", "2026-12-15T11:00:00Z")];
    await act(async () => { fire(); await new Promise((resolve) => setTimeout(resolve, 30)); });
    await screen.findByText("Brand new");
    first.unmount();
    world.threadItems = [];
    render(<Thread client={api} />);
    expect(screen.getByText("Second message")).toBeTruthy();
    expect(screen.queryByText("Ancient history")).toBeNull();
    expect(screen.queryByText("Brand new")).toBeNull();
    noSeed();
  });
});

describe("S64 other screens", () => {
  it("Who covered shows its skeleton first, then the ledger, and draws it at once on a second mount", async () => {
    const { api } = client(newWorld());
    const first = render(<WhoCovered client={api} />);
    expect(screen.getByRole("status", { name: "Loading the family's covers" })).toBeTruthy();
    expect(screen.queryByText(/Loading/)).toBeNull();
    await screen.findByText("1 of 2");
    first.unmount();
    render(<WhoCovered client={api} />);
    expect(screen.getByText("1 of 2")).toBeTruthy();
    expect(screen.queryByRole("status", { name: "Loading the family's covers" })).toBeNull();
    noSeed();
  });

  it("Fixes shows a skeleton and no Loading text while the thread loads", async () => {
    const { api } = client(newWorld());
    render(<Fixes client={api} />);
    expect(screen.getByRole("status", { name: "Loading the family's fixes" }).getAttribute("aria-busy")).toBe("true");
    expect(screen.queryByText(/Loading/)).toBeNull();
    await screen.findByText(/Nothing has broken yet/);
    noSeed();
  });
});

describe("S64 useOnboarding without options", () => {
  it("goes loading then ready, and starts empty on every mount", async () => {
    const seen: HookStatus[] = [];
    function Probe() {
      const state = useOnboarding(() => Promise.resolve("Kofi's list"));
      useEffect(() => { seen.push(state.status); }, [state.status]);
      return <p>{state.data ?? "none"}</p>;
    }
    const first = render(<Probe />);
    await screen.findByText("Kofi's list");
    first.unmount();
    expect(seen).toEqual(["loading", "ready"]);
    render(<Probe />);
    expect(screen.getByText("none")).toBeTruthy();
    await screen.findByText("Kofi's list");
  });
});

describe("S81 reload after a save", () => {
  it.each([["cached", { key: "slow", client: {} as Api }], ["uncached", undefined]])(
    "ends on the new data when an older load is still in flight (%s)",
    async (_name, options) => {
      const loads: ((value: string) => void)[] = [];
      const load = () => new Promise<string>((resolve) => loads.push(resolve));
      let save = async () => {};
      function Probe() {
        const state = useOnboarding(load, options);
        save = async () => { await state.action("save", () => state.retry()); };
        return <p>{state.data ?? "none"}</p>;
      }
      render(<Probe />);
      await waitFor(() => expect(loads).toHaveLength(1));
      let saved = Promise.resolve();
      await act(async () => { saved = save(); });
      expect(loads).toHaveLength(2);
      await act(async () => { loads[1]("after the save"); await saved; });
      await act(async () => { loads[0]("before the save"); });
      expect(screen.getByText("after the save")).toBeTruthy();
      if (options) expect(peek(options.client, "slow")).toBe("after the save");
    },
  );
});

describe("R1 a load under way does not undo a save", () => {
  it.each([["cached", { key: "late", client: {} as Api }], ["uncached", undefined]])("keeps what was just saved (%s)", async (_name, options) => {
    const loads: ((value: string) => void)[] = [];
    const load = () => new Promise<string>((resolve) => loads.push(resolve));
    let set = (_value: string) => {};
    let reload = async () => {};
    let status = "";
    function Probe() {
      const state = useOnboarding(load, options);
      set = state.setData; reload = state.retry; status = state.status;
      return <p>{state.data ?? "none"}</p>;
    }
    render(<Probe />);
    await waitFor(() => expect(loads).toHaveLength(1));
    await act(async () => { loads[0]("first"); });
    await act(async () => { void reload(); });
    expect(loads).toHaveLength(2);
    act(() => set("saved"));
    await act(async () => { loads[1]("before the save"); });
    expect(screen.getByText("saved")).toBeTruthy();
    expect(status).toBe("ready");
    if (options) expect(peek(options.client, "late")).toBe("saved");
  });
});

describe("S64 prefetch triggers", () => {
  it("hovering the Fixes link loads the fixes once, and a second hover within 30 seconds does not", async () => {
    const world = newWorld();
    const { api } = client(world);
    render(<Sidebar client={api} />);
    const link = screen.getByRole("link", { name: "Fixes" });
    fireEvent.pointerEnter(link);
    await waitFor(() => expect(world.calls["/thread"]).toBe(1), { timeout: 2000 });
    await waitFor(() => expect(peek(api, "fixes")).toBeDefined(), { timeout: 2000 });
    fireEvent.pointerEnter(link);
    fireEvent.focus(link);
    await act(async () => { await new Promise((resolve) => setTimeout(resolve, 500)); });
    expect(world.calls["/thread"]).toBe(1);
    noSeed();
  });

  it("hovering Explore loads nothing", async () => {
    const world = newWorld();
    const { api } = client(world);
    render(<Sidebar client={api} />);
    await waitFor(() => expect(world.calls["/me"]).toBeGreaterThan(0));
    fireEvent.pointerEnter(screen.getByRole("link", { name: "Explore" }));
    await act(async () => { await new Promise((resolve) => setTimeout(resolve, 500)); });
    expect(world.calls["/thread"]).toBeUndefined();
    expect(world.calls["/ledger"]).toBeUndefined();
  });
});

describe("S64 cached OnboardingState screens", () => {
  it("a second mount of Notes shows no status skeleton while the refresh is still pending", async () => {
    const world = newWorld();
    const { api: stub, get } = client(world);
    get.mockImplementation(async (path: string) => path === "/me/notes" ? { notes: [{ id: "n1", kind: "limit", text: "Kofi's note: max 1 extra pickup" }] } : answer(world, path));
    const first = render(<Notes client={stub} />);
    await screen.findByText("Kofi's note: max 1 extra pickup");
    first.unmount();
    let release!: () => void;
    const gate = new Promise<void>((resolve) => { release = resolve; });
    get.mockImplementation(async (path: string) => {
      if (path === "/me/notes") { await gate; return { notes: [{ id: "n1", kind: "limit", text: "Kofi's note: max 1 extra pickup" }, { id: "n2", kind: "limit", text: "Priya's note: no Sundays" }] }; }
      return answer(world, path);
    });
    render(<Notes client={stub} />);
    expect(screen.getByText("Kofi's note: max 1 extra pickup")).toBeTruthy();
    expect(screen.queryByRole("status")).toBeNull();
    await act(async () => { await new Promise((resolve) => setTimeout(resolve, 30)); });
    expect(screen.queryByRole("status")).toBeNull();
    release();
    await screen.findByText("Priya's note: no Sundays");
    expect(screen.queryByRole("status")).toBeNull();
    noSeed();
  });
});

describe("S64 /app gate", () => {
  it("shows a status skeleton and no Loading text while the family is being found", () => {
    window.history.replaceState(null, "", "/app");
    vi.spyOn(api, "get").mockImplementation(() => new Promise(() => undefined));
    render(<App />);
    const gate = screen.getByRole("status", { name: "Loading your family" });
    expect(gate.getAttribute("aria-busy")).toBe("true");
    expect(screen.queryByText(/Loading/)).toBeNull();
    window.history.replaceState(null, "", "/");
    noSeed();
  });
});
