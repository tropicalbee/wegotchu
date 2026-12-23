import { act, cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import type { Api } from "./api";
import { onMemberEvents } from "./events";
import { ForYouBell } from "./ForYouBell";
import { Fixes } from "./Fixes";
import { Desktop } from "./Desktop";
import { SettingsDesktop } from "./SettingsDesktop";
import { Thread } from "./Thread";
import { clear } from "./screenCache";
import { sendToThread } from "./threadIntent";
import { Composer } from "./Composer";
import * as sound from "./chime";

afterEach(() => { cleanup(); vi.restoreAllMocks(); vi.unstubAllGlobals(); window.history.replaceState(null, "", "/"); });
beforeEach(() => { vi.spyOn(sound, "chime").mockImplementation(() => undefined); });

const common = { run_id: "r1", reporter_id: "kofi", reporter_name: "Kofi", title: "You take Arun’s pickup", summary: "Priya takes Arun’s pickup at 17:30", mine: "Take Arun’s pickup at 17:30" };
const request = (plan_id = "p1", created_at = "2026-12-15T15:00:00Z") => ({ ...common, kind: "approval_requested", plan_id, created_at, closes_at: null, closes_text: null });
const applied = { ...common, kind: "plan_applied", plan_id: "p2", title: "Arun’s pickup is covered", mine: null, applied_at: "2026-12-15T10:00:00-08:00", taker_id: "ravi", taker_name: "Ravi" };
const declined = { ...common, kind: "plan_declined", plan_id: "p3", person_id: "mira", declined_at: "2026-12-15T09:00:00-08:00" };
const RUN = { kind: "run", run_id: "r1", reporter_id: "kofi", reporter_name: "Kofi", text: "My meeting runs late", ts: "2026-12-15T12:00:00Z", status: "done", summary: "Here’s a fix.", plan_ids: ["p1"] };
const card = {
  plan_id: "p1", run_id: "r1", title: "You take the pickup", summary: "Priya takes the pickup", mine: "Take the pickup at 17:30", others: [], steps: [], checked: true, fairness: null,
  approvals: [{ person_id: "priya", name: "Priya", decision: null, decided_by: null, decided_by_name: null, note: null, reason: null }],
  my_decision: null, can_approve: true, decide_for: [], ready_to_apply: false, applied: false, state: "open", superseded: false, superseded_by: null, cancelled: false, cancelled_by_name: null, can_cancel: false,
  closed: false, expired: false, closes_at: "2026-12-15T17:00:00-08:00", closes_text: "17:00", status_text: null, next_plan_id: null, retrying: false, gave_up: false,
};

/** A household whose inbox and thread the test changes, with a `push` for the member event stream. */
function world(options: { inbox?: unknown[]; thread?: unknown[]; card?: () => Promise<unknown> } = {}) {
  const state = { inbox: options.inbox ?? [], thread: options.thread ?? [] };
  let emit: () => void = () => undefined;
  const signals: AbortSignal[] = [];
  const api = {
    token: () => "token", session: () => ({ token: true }),
    get: vi.fn(async (path: string) => {
      if (path === "/me") return { person_id: "priya", name: "Priya", admin: false };
      if (path === "/me/inbox") return { items: state.inbox, running_run_id: null };
      if (path === "/ledger") return { people: [{ person_id: "priya", name: "Priya", covered: 0, total: 0 }] };
      if (path.startsWith("/thread")) return { items: state.thread, next_before: null };
      if (path === "/household/graph") return { nodes: [], edges: [] };
      if (path.startsWith("/runs/")) return { messages: [], plans: [] };
      if (path === "/plans/p1/card") return options.card ? options.card() : card;
      throw new Error(`Unexpected route ${path}`);
    }),
    post: vi.fn(async () => ({})),
    stream: vi.fn(async (_path: string, onEvent: () => void, signal: AbortSignal) => {
      emit = onEvent; signals.push(signal);
      await new Promise<void>((resolve) => signal.addEventListener("abort", () => resolve(), { once: true }));
    }),
    download: vi.fn(), join: vi.fn(),
  } as unknown as Api;
  const push = async () => { await act(async () => { emit(); await new Promise((resolve) => setTimeout(resolve, 0)); }); };
  return { api, state, signals, push };
}
const settle = () => act(async () => { await new Promise((resolve) => setTimeout(resolve, 5)); });
const bell = (name: string | RegExp = /^For you/) => screen.getByRole("button", { name });
const layout = (width: number) => vi.stubGlobal("matchMedia", (query: string) => ({ matches: width >= Number(/min-width: (\d+)px/.exec(query)?.[1] ?? Infinity), addEventListener: () => undefined, removeEventListener: () => undefined }));

describe("member events", () => {
  it("two listeners share one stream, closed only after the last leaves", async () => {
    const { api, signals, push } = world();
    const first = vi.fn();
    const second = vi.fn();
    const leaveFirst = onMemberEvents(api, first);
    const leaveSecond = onMemberEvents(api, second);
    await push();
    expect(api.stream).toHaveBeenCalledTimes(1);
    expect(first).toHaveBeenCalledTimes(1);
    expect(second).toHaveBeenCalledTimes(1);
    leaveFirst();
    expect(signals[0].aborted).toBe(false);
    leaveSecond();
    expect(signals[0].aborted).toBe(true);
    onMemberEvents(api, first)();
    expect(api.stream).toHaveBeenCalledTimes(2);
  });

  it("tells the listeners still there when the stream itself fails", async () => {
    const failure = new Error("stream");
    const api = { stream: vi.fn(async () => { throw failure; }) } as unknown as Api;
    const heard = vi.fn();
    const gone = vi.fn();
    onMemberEvents(api, heard);
    onMemberEvents(api, gone)();
    await settle();
    expect(heard).toHaveBeenCalledWith(failure);
    expect(gone).not.toHaveBeenCalled();
  });
});

describe("the bell in the header", () => {
  it.each([["Fixes", Fixes], ["Settings", SettingsDesktop], ["the thread", Desktop]])("sits in the title bar on %s, with no sidebar entry", async (_name, Screen) => {
    const { api } = world({ inbox: [request()] });
    render(<Screen client={api} />);
    const button = await screen.findByRole("button", { name: "For you, 1 needs you" });
    expect(screen.getAllByRole("button", { name: /^For you/ })).toHaveLength(1);
    expect(button.closest("header")).not.toBeNull();
    expect(within(screen.getByRole("navigation", { name: "Main" })).queryByRole("button")).toBeNull();
  });

  it("badges the count: none, 2, then 9+", async () => {
    const { api, state, push } = world();
    render(<ForYouBell client={api} />);
    await settle();
    expect(bell("For you").textContent).toBe("");
    state.inbox = [request("a"), request("b")];
    await push();
    expect(bell("For you, 2 need you").textContent).toBe("2");
    state.inbox = Array.from({ length: 12 }, (_, index) => request(`n${index}`));
    await push();
    expect(bell("For you, 12 need you").textContent).toBe("9+");
  });

  it("one thing waiting reads as singular", async () => {
    const { api } = world({ inbox: [request()] });
    render(<ForYouBell client={api} />);
    expect(await screen.findByRole("button", { name: "For you, 1 needs you" })).toBeTruthy();
  });

  it.each([[390, false], [900, true], [1440, true]])("at %i wide the sheet is a side panel: %s", async (width, panel) => {
    layout(width);
    const { api } = world();
    render(<ForYouBell client={api} />);
    await settle();
    fireEvent.click(bell());
    expect(screen.getByRole("dialog", { name: "For you" }).className.includes("w-[24.5rem]")).toBe(panel);
  });

  it("toggles, and Escape closes it and returns focus to the bell", async () => {
    const { api } = world();
    render(<ForYouBell client={api} />);
    await settle();
    bell().focus();
    fireEvent.click(bell());
    expect(bell().getAttribute("aria-expanded")).toBe("true");
    fireEvent.click(bell());
    expect(screen.queryByRole("dialog")).toBeNull();
    bell().focus();
    fireEvent.click(bell());
    fireEvent.keyDown(screen.getByRole("dialog"), { key: "Escape" });
    await settle();
    expect(screen.queryByRole("dialog")).toBeNull();
    expect(document.activeElement).toBe(bell());
  });
});

describe("a new request", () => {
  const swinging = () => bell().querySelector("svg")!.getAttribute("class")!.includes("motion-safe:animate-[bell-swing");

  it("chimes, swings and says so once; never on first load, twice, or for covered or declined notes", async () => {
    const { api, state, push } = world({ inbox: [request("old")] });
    render(<ForYouBell client={api} />);
    await settle();
    expect(sound.chime).not.toHaveBeenCalled();
    expect(swinging()).toBe(false);
    expect(screen.getByRole("status").textContent).toBe("");
    state.inbox = [request("old"), applied, declined];
    await push();
    expect(sound.chime).not.toHaveBeenCalled();
    state.inbox = [request("old"), request("new", "2026-12-15T16:00:00Z")];
    await push();
    expect(sound.chime).toHaveBeenCalledTimes(1);
    expect(swinging()).toBe(true);
    expect(screen.getByRole("status").textContent).toBe("Kofi could use a hand");
    expect(screen.getByRole("status").className).toContain("sr-only");
    await push();
    state.inbox = [];
    await push();
    state.inbox = [request("new")];
    await push();
    expect(sound.chime).toHaveBeenCalledTimes(1);
  });

  it("stays quiet for a plan seen on an earlier screen, and treats a new session as a first load", async () => {
    const { api, state } = world({ inbox: [request("a")] });
    render(<ForYouBell client={api} />);
    await settle();
    cleanup();
    state.inbox = [request("a"), request("b")];
    render(<ForYouBell client={api} />);
    await settle();
    expect(sound.chime).toHaveBeenCalledTimes(1);
    cleanup();
    clear(api);
    state.inbox = [request("c")];
    render(<ForYouBell client={api} />);
    await settle();
    expect(sound.chime).toHaveBeenCalledTimes(1);
  });

  it("an approval clears the bell when the member event arrives", async () => {
    const { api, state, push } = world({ inbox: [request()], thread: [RUN] });
    vi.mocked(api.post).mockImplementation(async () => { state.inbox = []; return {} as never; });
    render(<Thread client={api} />);
    await screen.findByRole("button", { name: "For you, 1 needs you" });
    fireEvent.click(await screen.findByRole("button", { name: "Approve" }));
    await waitFor(() => expect(api.post).toHaveBeenCalled());
    await push();
    await waitFor(() => expect(bell("For you")).toBeTruthy());
  });
});

describe("asking the thread from another screen", () => {
  it("opening a plan from Fixes lands on the card that loads later", async () => {
    let arrive: (value: unknown) => void = () => undefined;
    const late = new Promise((resolve) => { arrive = resolve; });
    let cards = 0;
    const { api } = world({ inbox: [request()], thread: [RUN], card: () => (cards++ ? late : Promise.resolve(card)) });
    const scroll = vi.fn();
    Element.prototype.scrollIntoView = scroll;
    window.history.replaceState(null, "", "/app/fixes");
    const fixes = render(<Fixes client={api} />);
    fireEvent.click(await screen.findByRole("button", { name: "For you, 1 needs you" }));
    fireEvent.click(within(screen.getByRole("dialog")).getByRole("button", { name: /Kofi could use a hand/ }));
    expect(window.location.pathname).toBe("/app");
    fixes.unmount();
    clear(api);
    render(<Desktop client={api} />);
    await settle();
    expect(scroll).not.toHaveBeenCalled();
    await act(async () => { arrive(card); await late; });
    await waitFor(() => expect(scroll).toHaveBeenCalled());
    expect((scroll.mock.contexts[0] as Element).id).toBe("plan-p1");
    delete (Element.prototype as Partial<Element>).scrollIntoView;
  });

  it("rests on the asked-for plan: a new message does not pull it to the bottom until the person moves", async () => {
    window.history.replaceState(null, "", "/app");
    const { api, state, push } = world({ thread: [RUN] });
    Element.prototype.scrollIntoView = vi.fn();
    render(<Desktop client={api} />);
    await settle();
    const log = screen.getByRole("log");
    Object.defineProperties(log, { scrollHeight: { value: 1000 }, clientHeight: { value: 900 }, scrollTop: { value: 0, writable: true } });
    await act(async () => sendToThread({ plan: "p1" }));
    const say = async (id: string) => { state.thread = [...state.thread, { kind: "message", id, person_id: "kofi", name: "Kofi", text: id, ts: "2026-12-15T13:00:00Z" }]; await push(); };
    await say("first");
    expect(log.scrollTop).toBe(0);
    fireEvent.wheel(log);
    await say("second");
    expect(log.scrollTop).toBe(1000);
    delete (Element.prototype as Partial<Element>).scrollIntoView;
  });

  it("drops a plan that is not in the loaded thread once loading has finished", async () => {
    const { api, state, push } = world({ inbox: [request("gone")] });
    const scroll = vi.fn();
    Element.prototype.scrollIntoView = scroll;
    render(<Desktop client={api} />);
    fireEvent.click(await screen.findByRole("button", { name: "For you, 1 needs you" }));
    await settle();
    fireEvent.click(within(screen.getByRole("dialog")).getByRole("button", { name: /Kofi could use a hand/ }));
    await settle();
    state.thread = [{ ...RUN, plan_ids: ["gone"] }];
    vi.mocked(api.get).mockImplementation((get => async (path: string) => path === "/plans/gone/card" ? { ...card, plan_id: "gone" } : get(path))(vi.mocked(api.get).getMockImplementation()!) as never);
    await push();
    await screen.findByText("My meeting runs late");
    await settle();
    expect(scroll).not.toHaveBeenCalled();
    delete (Element.prototype as Partial<Element>).scrollIntoView;
  });

  it("Say thanks from Settings fills the box on the thread, unsent", async () => {
    const { api } = world({ inbox: [applied] });
    window.history.replaceState(null, "", "/app/settings");
    const settings = render(<SettingsDesktop client={api} />);
    await settle();
    fireEvent.click(bell());
    fireEvent.click(within(screen.getByRole("dialog")).getByRole("button", { name: "Say thanks" }));
    expect(window.location.pathname).toBe("/app");
    settings.unmount();
    render(<Desktop client={api} />);
    expect((screen.getByLabelText("Message the family") as HTMLTextAreaElement).value).toBe("Thank you so much, Ravi");
    expect(api.post).not.toHaveBeenCalled();
    expect(window.location.href).not.toContain("Ravi");
    expect(JSON.stringify([window.localStorage, window.sessionStorage])).not.toContain("Ravi");
  });
});

describe("after the first look", () => {
  /** A log with room to scroll: 1000 tall, 900 shown, at the top. */
  const tall = () => {
    const log = screen.getByRole("log");
    Object.defineProperties(log, { scrollHeight: { value: 1000 }, clientHeight: { value: 900 }, scrollTop: { value: 0, writable: true } });
    return log;
  };
  const watchScroll = () => { const scroll = vi.fn(); Element.prototype.scrollIntoView = scroll; return scroll; };
  afterEach(() => { delete (Element.prototype as Partial<Element>).scrollIntoView; });

  it("a note tapped right after the chime still lands on its card when it arrives", async () => {
    let arrive: (value: unknown) => void = () => undefined;
    const late = new Promise((resolve) => { arrive = resolve; });
    const { api, state, push } = world({ card: () => late });
    const scroll = watchScroll();
    window.history.replaceState(null, "", "/app");
    render(<Desktop client={api} />);
    await settle();
    state.thread = [RUN];
    state.inbox = [request()];
    await push();
    fireEvent.click(bell("For you, 1 needs you"));
    fireEvent.click(within(screen.getByRole("dialog")).getByRole("button", { name: /Kofi could use a hand/ }));
    await settle();
    expect(scroll).not.toHaveBeenCalled();
    await act(async () => { arrive(card); await late; });
    await waitFor(() => expect(scroll).toHaveBeenCalled());
  });

  it("once the person moves, a card that loads later does not pull them back", async () => {
    let arrive: (value: unknown) => void = () => undefined;
    const late = new Promise((resolve) => { arrive = resolve; });
    const { api } = world({ thread: [{ ...RUN, plan_ids: ["p1", "p2"] }] });
    const base = vi.mocked(api.get).getMockImplementation()! as (path: string) => Promise<unknown>;
    vi.mocked(api.get).mockImplementation((async (path: string) => path === "/plans/p2/card" ? late : base(path)) as never);
    const scroll = watchScroll();
    window.history.replaceState(null, "", "/app");
    render(<Desktop client={api} />);
    await waitFor(() => expect(document.getElementById("plan-p1")).not.toBeNull());
    await act(async () => sendToThread({ plan: "p1" }));
    expect(scroll).toHaveBeenCalledTimes(1);
    fireEvent.wheel(screen.getByRole("log"));
    await act(async () => { arrive({ ...card, plan_id: "p2" }); await late; });
    expect(document.getElementById("plan-p2")).not.toBeNull();
    expect(scroll).toHaveBeenCalledTimes(1);
  });

  it("sending a message after opening a plan follows the newest message again", async () => {
    const { api } = world({ thread: [RUN] });
    vi.mocked(api.post).mockImplementation((async () => ({ kind: "message", message: { id: "mine", person_id: "priya", name: "Priya", text: "On my way", ts: "2026-12-15T14:00:00Z" } })) as never);
    watchScroll();
    window.history.replaceState(null, "", "/app");
    render(<Desktop client={api} />);
    await settle();
    const log = tall();
    await act(async () => sendToThread({ plan: "p1" }));
    fireEvent.change(screen.getByLabelText("Message the family"), { target: { value: "On my way" } });
    await act(async () => { fireEvent.click(screen.getByRole("button", { name: "Send" })); });
    await settle();
    expect(log.scrollTop).toBe(1000);
  });

  it("shows the last count at once on the next screen, while the inbox is still on the way", async () => {
    const { api } = world({ inbox: [request()] });
    render(<ForYouBell client={api} />);
    await settle();
    cleanup();
    vi.mocked(api.get).mockImplementation(() => new Promise(() => undefined));
    render(<ForYouBell client={api} />);
    expect(bell("For you, 1 needs you")).toBeTruthy();
  });

  it("reads the inbox again when the page becomes visible", async () => {
    const shown = vi.spyOn(document, "visibilityState", "get").mockReturnValue("hidden");
    const { api, state } = world();
    render(<ForYouBell client={api} />);
    await settle();
    state.inbox = [request()];
    fireEvent(document, new Event("visibilitychange"));
    await settle();
    expect(bell("For you")).toBeTruthy();
    shown.mockReturnValue("visible");
    fireEvent(document, new Event("visibilitychange"));
    await settle();
    expect(bell("For you, 1 needs you")).toBeTruthy();
  });

  it("an unlocked phone refreshes the thread too, so the note finds its card", async () => {
    const shown = vi.spyOn(document, "visibilityState", "get").mockReturnValue("visible");
    const { api, state } = world();
    const scroll = watchScroll();
    window.history.replaceState(null, "", "/app");
    render(<Desktop client={api} />);
    await settle();
    state.thread = [RUN];
    state.inbox = [request()];
    fireEvent(document, new Event("visibilitychange"));
    await settle();
    fireEvent.click(bell("For you, 1 needs you"));
    fireEvent.click(within(screen.getByRole("dialog")).getByRole("button", { name: /Kofi could use a hand/ }));
    await waitFor(() => expect(scroll).toHaveBeenCalled());
    expect(shown).toHaveBeenCalled();
  });

  it("forgets a waiting message when the session changes", async () => {
    let change: () => void = () => undefined;
    const api = { onSessionChange: (listener: () => void) => { change = listener; return () => undefined; } } as unknown as Api;
    sendToThread({ say: "Thank you so much, Ravi" }, api);
    change();
    render(<Composer send={vi.fn()} pending={false} offline={false} chips={[]} />);
    expect((screen.getByLabelText("Message the family") as HTMLTextAreaElement).value).toBe("");
  });

  it("the bell has a phone-sized hit area", async () => {
    render(<ForYouBell client={world().api} />);
    await settle();
    expect(bell().className).toContain("after:absolute after:-inset-1 after:content-['']");
  });
});
