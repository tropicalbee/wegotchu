import { act, cleanup, fireEvent, render, renderHook, screen, waitFor, within } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { Thread, ThreadLog } from "./Thread.tsx";
import { PlanCard } from "./PlanCard";
import { Join } from "./Join";
import { useThread } from "./useThread";
import { useForYou } from "./useForYou";
import { chipsFor, Composer } from "./Composer";
import { invalidate, peek } from "./screenCache";
import type { Api } from "./api";
import type { Approval, Card } from "./threadModel";

afterEach(cleanup);

const approval = (person_id: string, name: string, decision: Approval["decision"] = null): Approval => ({ person_id, name, decision, decided_by: null, decided_by_name: null, note: null, reason: null });
/** A full open card; each test overrides what it needs. */
function cardOf(overrides: Partial<Card> = {}): Card {
  return {
    plan_id: "plan", run_id: "run", title: "You take the pickup", summary: "Priya takes the pickup",
    mine: "Take the pickup at 17:30", others: [], steps: [], checked: true, fairness: null,
    approvals: [approval("priya", "Priya"), approval("tomasz", "Tomasz", "approve")],
    my_decision: null, can_approve: false, decide_for: [], ready_to_apply: false, applied: false, state: "open",
    superseded: false, superseded_by: null, cancelled: false, cancelled_by_name: null, can_cancel: true,
    closed: false, expired: false, closes_at: "2026-12-15T17:00:00-08:00", closes_text: "17:00", status_text: null,
    next_plan_id: null, retrying: false, gave_up: false,
    ...overrides,
  };
}

function client() {
  return {
    get: vi.fn(async (path: string) => {
      if (path === "/me") return { person_id: "william", name: "William" };
      if (path === "/me/inbox") return { items: [], running_run_id: null };
      if (path === "/ledger") return { people: [] };
      if (path.startsWith("/thread")) return { items: [], next_before: null };
      throw new Error(`Unexpected route ${path}`);
    }),
    post: vi.fn(async () => ({ kind: "message", message: { id: "hello", person_id: "william", name: "William", text: "Running late", ts: "2026-12-15T12:00:00Z" } })),
    stream: vi.fn(async (_path: string, _callback: unknown, signal: AbortSignal) => {
      await new Promise<void>((resolve) => signal.addEventListener("abort", () => resolve(), { once: true }));
    }),
    token: () => "token", download: vi.fn(), join: vi.fn(),
  } as unknown as Api;
}

describe("family thread", () => {
  it("renders a legacy run without inventing a missing reporter", async () => {
    const base = client();
    const api = { ...base, get: async (path: string) => {
      if (path === "/thread") return { items: [{ kind: "run", run_id: "legacy", reporter_id: null, reporter_name: null, text: "A plan changed", ts: "2026-12-15T12:00:00Z", status: "done", summary: "Calendars are updated.", plan_ids: [] }], next_before: null };
      if (path === "/ledger") return { people: [] };
      if (path === "/runs/legacy") return { messages: [], plans: [] };
      return base.get(path);
    } } as Api;
    render(<Thread client={api} />);
    expect(await screen.findByText("A plan changed")).toBeTruthy();
    expect(await screen.findByText("Calendars are updated.")).toBeTruthy();
    expect(screen.queryByRole("alert")).toBeNull();
    expect(screen.queryByText("Sarah")).toBeNull();
  });

  it("shows the empty state; a question chip sends, a change chip starts the sentence", async () => {
    const api = client();
    render(<Thread client={api} />);
    expect(await screen.findByText("Tell the family what changed")).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: "Running late" }));
    expect((screen.getByLabelText("Message the family") as HTMLTextAreaElement).value).toBe("@wegotchu I’m running late, till ");
    expect(api.post).not.toHaveBeenCalled();
    fireEvent.change(screen.getByLabelText("Message the family"), { target: { value: "Running late" } });
    fireEvent.click(screen.getByRole("button", { name: "Send" }));
    await waitFor(() => expect(api.post).toHaveBeenCalledWith("/chat", { text: "Running late", client_id: expect.any(String) }));
    expect(await screen.findByText("Running late", { selector: "p" })).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: "Who has pickup?" }));
    await waitFor(() => expect(api.post).toHaveBeenCalledWith("/chat", { text: "Who has pickup?", client_id: expect.any(String) }));
  });

  it("responds to offline and online events", async () => {
    render(<Thread client={client()} />);
    await screen.findByText("Tell the family what changed");
    act(() => window.dispatchEvent(new Event("offline")));
    expect(screen.getByText("You’re offline. Your message stays here until you’re back.")).toBeTruthy();
    act(() => window.dispatchEvent(new Event("online")));
    expect(screen.queryByText("You’re offline. Your message stays here until you’re back.")).toBeNull();
  });

  it("keeps a question answer local with its query closed by default", async () => {
    const api = client();
    vi.mocked(api.post).mockResolvedValue({ kind: "answer", text: "William has pickup.", cypher: "MATCH (p:Person) RETURN p.name LIMIT 1" });
    render(<Thread client={api} />);
    await screen.findByText("Tell the family what changed");
    fireEvent.change(screen.getByLabelText("Message the family"), { target: { value: "Who drives today?" } });
    fireEvent.click(screen.getByRole("button", { name: "Send" }));
    expect(await screen.findByText("William has pickup.")).toBeTruthy();
    expect(screen.getByText("Who drives today?")).toBeTruthy();
    expect(screen.queryByText("MATCH (p:Person) RETURN p.name LIMIT 1")).toBeNull();
    fireEvent.click(screen.getByRole("button", { name: "Show query" }));
    expect(screen.getByText("MATCH (p:Person) RETURN p.name LIMIT 1")).toBeTruthy();
    expect(api.post).toHaveBeenCalledTimes(1);
  });

  it("consumes an invitation fragment once and clears it before joining", async () => {
    // Signed out: a signed-in device is asked first.
    const api = { ...client(), token: () => null };
    window.history.replaceState(null, "", "/app/join#code=invite-secret");
    vi.mocked(api.join).mockImplementation(async () => {
      expect(window.location.hash).toBe("");
      return { token: "joined", person_id: "william", admin: false };
    });
    render(<Join client={api} />);
    await waitFor(() => expect(api.join).toHaveBeenCalledWith("invite-secret"));
    expect(api.join).toHaveBeenCalledTimes(1);
    await waitFor(() => expect(window.location.pathname).toBe("/app"));
  });

  it("only offers approval when the server allows it", () => {
    const card = cardOf();
    const actions = { approve: vi.fn(), decline: vi.fn(), apply: vi.fn(), cancel: vi.fn(), download: vi.fn() };
    const view = render(<PlanCard card={card} viewerId="priya" {...actions} />);
    expect(screen.queryByRole("button", { name: "Approve" })).toBeNull();
    view.rerender(<PlanCard card={{ ...card, can_approve: true }} viewerId="priya" {...actions} />);
    fireEvent.click(screen.getByRole("button", { name: "Approve" }));
    expect(actions.approve).toHaveBeenCalledWith("plan");
  });

  it("renders a whole thread from the server with names outside the seed", async () => {
    const SEED = ["Sarah", "William", "Ellie", "Emma", "Sophie"];
    const card = cardOf({ plan_id: "p1", run_id: "r1", title: "You take School pickup", summary: "Priya takes the school pickup", mine: "Take School pickup at 17:30", steps: [{ time: "17:30", text: "School pickup, was 18:00" }], fairness: { covered: 2, of: 5 }, can_approve: true, approvals: [approval("priya", "Priya"), approval("tomasz", "Tomasz", "approve")] });
    const api = { ...client(), get: async (path: string) => {
      if (path === "/me") return { person_id: "priya", name: "Priya" };
      if (path === "/me/inbox") return { items: [], running_run_id: null };
      if (path === "/ledger") return { people: [{ person_id: "priya", name: "Priya", covered: 2, total: 5 }, { person_id: "tomasz", name: "Tomasz", covered: 1, total: 5 }, { person_id: "keiko", name: "Keiko", covered: 0, total: 5 }] };
      if (path === "/thread") return { items: [
        { kind: "message", id: "m1", person_id: "tomasz", name: "Tomasz", text: "Thanks all", ts: "2026-12-15T10:00:00Z" },
        { kind: "run", run_id: "r1", reporter_id: "keiko", reporter_name: "Keiko", text: "Keiko is stuck at work", ts: "2026-12-15T11:00:00Z", status: "done", summary: "We’ve got School pickup. Here’s a fix that works for everyone.", plan_ids: ["p1"] },
      ], next_before: null };
      if (path === "/runs/r1") return { messages: [{ id: "a1", from_agent: "priya", kind: "accept", public_text: "can cover pickup." }, { id: "a2", from_agent: "tomasz", kind: "counter", public_text: "can move to 17:30." }], plans: [{ applied: false, rejected_for: "fairness", rejected_person: "keiko" }] };
      if (path === "/plans/p1/card") return card;
      throw new Error(`Unexpected route ${path}`);
    } } as Api;
    const view = render(<Thread client={api} />);
    expect(await screen.findByText("You take School pickup")).toBeTruthy();
    expect(screen.getByRole("button", { name: "Approve" })).toBeTruthy();
    expect(screen.getByRole("button", { name: "Why not Tomasz?" })).toBeTruthy();
    fireEvent.click(await screen.findByRole("button", { name: /How we got here/ }));
    expect(await screen.findByText("Tomasz’s agent")).toBeTruthy();
    expect(screen.getByText(/not Keiko again, Keiko covered 0 of the last 5/)).toBeTruthy();
    for (const name of SEED) expect(view.container.textContent).not.toContain(name);
  });

  it("posts the approve body for the viewer, for someone else, with and without a reason, and cancels", async () => {
    const base = client();
    const post = vi.fn(async () => ({}));
    const card = cardOf({ plan_id: "p1", can_approve: true });
    const api = { ...base, post, get: async (path: string) => {
      if (path === "/me") return { person_id: "priya", name: "Priya" };
      if (path === "/thread") return { items: [{ kind: "run", run_id: "r1", reporter_id: "priya", reporter_name: "Priya", text: "Late", ts: "2026-12-15T11:00:00Z", status: "done", summary: "Fix", plan_ids: ["p1"] }], next_before: null };
      if (path === "/runs/r1") return { messages: [], plans: [] };
      if (path === "/plans/p1/card") return card;
      return base.get(path);
    } } as unknown as Api;
    const { result } = renderHook(() => useThread(api));
    await waitFor(() => expect(result.current.state.cards.p1).toBeTruthy());
    await act(async () => { await result.current.decline("p1", { reason: "  I have a work call " }); });
    expect(post).toHaveBeenLastCalledWith("/plans/p1/approve", { person_id: "priya", decision: "decline", reason: "I have a work call" });
    await act(async () => { await result.current.decline("p1", { reason: "   " }); });
    expect(post).toHaveBeenLastCalledWith("/plans/p1/approve", { person_id: "priya", decision: "decline" });
    await act(async () => { await result.current.approve("p1", "ravi-id"); });
    expect(post).toHaveBeenLastCalledWith("/plans/p1/approve", { person_id: "ravi-id", decision: "approve" });
    await act(async () => { await result.current.cancel("p1"); });
    expect(post).toHaveBeenLastCalledWith("/plans/p1/cancel", {});
  });

  it("marks a plan failed when its answer is rejected and clears it when the next attempt starts", async () => {
    const base = client();
    let fail = true;
    const post = vi.fn(async () => { if (fail) throw new Error("offline"); return {}; });
    const api = { ...base, post } as unknown as Api;
    const { result } = renderHook(() => useThread(api));
    await waitFor(() => expect(result.current.state.status).toBe("ready"));
    await act(async () => { await result.current.approve("p1"); });
    expect(result.current.failed.p1).toBe(true);
    fail = false;
    await act(async () => { await result.current.approve("p1"); });
    expect(result.current.failed.p1).toBe(false);
  });

  it("does not call an answer unsaved when the refresh after it fails, or when Update calendars fails", async () => {
    const base = client();
    let failThread = false; let failApply = false;
    const post = vi.fn(async (path: string) => { if (failApply && path.endsWith("/apply")) throw new Error("conflict"); return {}; });
    const api = { ...base, post, get: async (path: string) => { if (failThread && path === "/thread") throw new Error("down"); return base.get(path); } } as unknown as Api;
    const { result } = renderHook(() => useThread(api));
    await waitFor(() => expect(result.current.state.status).toBe("ready"));
    failThread = true;
    await act(async () => { await result.current.approve("p1"); });
    expect(post).toHaveBeenCalledWith("/plans/p1/approve", expect.anything());
    expect(result.current.error).not.toBe("");
    expect(result.current.failed.p1).toBeFalsy();
    failThread = false; failApply = true;
    await act(async () => { await result.current.apply("p1"); });
    expect(result.current.error).not.toBe("");
    expect(result.current.failed.p1).toBeFalsy();
  });

  it("an answer for someone else leaves the viewer's own decision on the card until the refresh lands", async () => {
    const base = client();
    const card = cardOf({ plan_id: "p1", can_approve: true, my_decision: null, decide_for: [{ person_id: "ravi-id", name: "Ravi" }], approvals: [approval("priya", "Priya"), approval("ravi-id", "Ravi")] });
    let release: () => void = () => {};
    let hold: Promise<void> | null = null;
    const api = { ...base, post: vi.fn(async () => ({})), get: async (path: string) => {
      if (path === "/me") return { person_id: "priya", name: "Priya" };
      if (path === "/thread") { if (hold) await hold; return { items: [{ kind: "run", run_id: "r1", reporter_id: "priya", reporter_name: "Priya", text: "Late", ts: "2026-12-15T11:00:00Z", status: "done", summary: "Fix", plan_ids: ["p1"] }], next_before: null }; }
      if (path === "/runs/r1") return { messages: [], plans: [] };
      if (path === "/plans/p1/card") return card;
      return base.get(path);
    } } as unknown as Api;
    const { result } = renderHook(() => useThread(api));
    await waitFor(() => expect(result.current.state.cards.p1).toBeTruthy());
    hold = new Promise<void>((resolve) => { release = resolve; });
    let done: Promise<unknown> = Promise.resolve();
    await act(async () => { done = Promise.resolve(result.current.approve("p1", "ravi-id")); });
    await waitFor(() => expect(result.current.state.cards.p1.decide_for).toEqual([]));
    const midway = result.current.state.cards.p1;
    expect(midway.approvals.find((row) => row.person_id === "ravi-id")?.decision).toBe("approve");
    expect(midway.my_decision).toBeNull();
    expect(midway.can_approve).toBe(true);
    release();
    await act(async () => { await done; });
  });

  it("a download in flight leaves another plan's Approve button enabled", async () => {
    const base = client();
    const applied = cardOf({ plan_id: "p1", applied: true, state: "applied", can_approve: false, can_cancel: false });
    const open = cardOf({ plan_id: "p2", can_approve: true });
    const download = vi.fn(() => new Promise<void>(() => {}));
    const api = { ...base, download, get: async (path: string) => {
      if (path === "/me") return { person_id: "priya", name: "Priya" };
      if (path === "/thread") return { items: [{ kind: "run", run_id: "r1", reporter_id: "priya", reporter_name: "Priya", text: "Late", ts: "2026-12-15T11:00:00Z", status: "done", summary: "Fix", plan_ids: ["p1", "p2"] }], next_before: null };
      if (path === "/runs/r1") return { messages: [], plans: [] };
      if (path === "/plans/p1/card") return applied;
      if (path === "/plans/p2/card") return open;
      return base.get(path);
    } } as unknown as Api;
    render(<Thread client={api} />);
    await waitFor(() => expect(screen.getAllByRole("button", { name: /Details/ })).toHaveLength(2));
    fireEvent.click(screen.getAllByRole("button", { name: /Details/ })[0]);
    fireEvent.click(within(screen.getByRole("dialog")).getByRole("button", { name: /Download \.ics/ }));
    await waitFor(() => expect(download).toHaveBeenCalled());
    fireEvent.click(within(screen.getByRole("dialog")).getByRole("button", { name: "Close" }));
    expect((screen.getByRole("button", { name: "Approve" }) as HTMLButtonElement).disabled).toBe(false);
  });

  it("builds the question chip from the household and omits it when nobody else exists", () => {
    const people = [{ person_id: "a1", name: "Priya" }, { person_id: "b2", name: "Tomasz" }];
    expect(chipsFor(people, "a1").map((chip) => chip.label)).toEqual(["Running late", "What’s my day?", "Why not Tomasz?", "Who has pickup?"]);
    expect(chipsFor(people.slice(0, 1), "a1").map((chip) => chip.label)).not.toContain("Why not Priya?");
    expect(chipsFor([], undefined).map((chip) => chip.text).join(" ")).not.toMatch(/Sarah|William|Ellie|Emma|Sophie/);
  });

  it("shows the join screen without any family names", () => {
    window.history.replaceState(null, "", "/app/join");
    const view = render(<Join client={client()} />);
    for (const name of ["Sarah", "William", "Ellie", "Emma", "Sophie"]) expect(view.container.textContent).not.toContain(name);
  });
});

describe("For you in the family thread", () => {
  const common = { run_id: "r1", reporter_id: "kofi", reporter_name: "Kofi", title: "You take Arun’s pickup", summary: "Priya takes Arun’s pickup at 17:30", mine: "Take Arun’s pickup at 17:30" };
  const REQUEST = { ...common, kind: "approval_requested", plan_id: "p1", created_at: "2026-12-15T15:00:00Z", closes_at: "2026-12-15T16:00:00-08:00", closes_text: "16:00" };
  const APPLIED = { ...common, kind: "plan_applied", plan_id: "p2", title: "Arun’s pickup is covered", summary: "Ravi takes Arun’s pickup at 17:30", mine: null, applied_at: "2026-12-15T10:00:00-08:00", taker_id: "ravi", taker_name: "Ravi" };
  const DECLINED = { ...common, kind: "plan_declined", plan_id: "p3", person_id: "mira", declined_at: "2026-12-15T09:00:00-08:00" };
  const RUN = { kind: "run", run_id: "r1", reporter_id: "kofi", reporter_name: "Kofi", text: "My meeting runs late", ts: "2026-12-15T12:00:00Z", status: "done", summary: "Here’s a fix for Arun’s pickup.", plan_ids: ["p1"] };

  /** A thread whose inbox holds `items`; `cards` answers /plans/{id}/card, a missing id throws. */
  function inboxClient(items: unknown[], cards: Record<string, Card> = {}, thread: unknown[] = []) {
    const base = client();
    const calls: string[] = [];
    const api = { ...base, get: vi.fn(async (path: string) => {
      calls.push(path);
      if (path === "/me") return { person_id: "priya", name: "Priya" };
      if (path === "/me/inbox") return { items, running_run_id: null };
      if (path === "/ledger") return { people: [{ person_id: "priya", name: "Priya", covered: 0, total: 0 }, { person_id: "mira", name: "Mira", covered: 0, total: 0 }, { person_id: "kofi", name: "Kofi", covered: 0, total: 0 }] };
      if (path === "/thread") return { items: thread, next_before: null };
      if (path.startsWith("/runs/")) return { messages: [], plans: [] };
      const card = /^\/plans\/([^/]+)\/card$/.exec(path);
      if (card) { if (cards[card[1]]) return cards[card[1]]; throw new Error("no card"); }
      return base.get(path);
    }) } as unknown as Api;
    return { api, calls };
  }

  it("the inbox reaches the bell and the sheet", async () => {
    const { api } = inboxClient([REQUEST]);
    render(<Thread client={api} />);
    fireEvent.click(await screen.findByRole("button", { name: "For you, 1 needs you" }));
    expect(within(screen.getByRole("dialog", { name: "For you" })).getByText("Kofi could use a hand")).toBeTruthy();
    for (const name of ["Sarah", "William", "Ellie", "Emma", "Sophie"]) expect(document.body.textContent).not.toContain(name);
  });

  it("fetches a card only for a declined item, once per refresh", async () => {
    const declinedCard = cardOf({ plan_id: "p3", state: "declined", retrying: true, approvals: [approval("mira", "Mira", "decline")] });
    const { api, calls } = inboxClient([REQUEST, APPLIED, DECLINED], { p3: declinedCard });
    const { result } = renderHook(() => useForYou(api));
    await waitFor(() => expect(result.current.forYou.earlier.map((n) => n.plan_id)).toEqual(["p2", "p3"]));
    await act(async () => { await result.current.retry(); });
    const cardCalls = calls.filter((path) => path.endsWith("/card"));
    expect(cardCalls).toEqual(["/plans/p3/card", "/plans/p3/card"]);
    expect(calls.filter((path) => path === "/me/inbox")).toHaveLength(2);
    expect((api.stream as ReturnType<typeof vi.fn>).mock.calls.filter(([path]) => path === "/me/events")).toHaveLength(1);
  });

  it("a declined plan already in the thread is read once per refresh, not twice", async () => {
    const card = cardOf({ plan_id: "p1", run_id: "r1", state: "declined", gave_up: true, approvals: [approval("mira", "Mira", "decline")] });
    const { api, calls } = inboxClient([{ ...DECLINED, plan_id: "p1" }], { p1: card }, [RUN]);
    const { result } = renderHook(() => useForYou(api));
    await waitFor(() => expect(result.current.forYou.earlier).toHaveLength(1));
    await act(async () => { await result.current.retry(); });
    expect(calls.filter((path) => path === "/plans/p1/card")).toHaveLength(2);
  });

  it("a declined note follows its card when the retry gives up", async () => {
    const cards = { p3: cardOf({ plan_id: "p3", state: "declined", retrying: true, approvals: [approval("mira", "Mira", "decline")] }) };
    const { api } = inboxClient([DECLINED], cards);
    const { result } = renderHook(() => useForYou(api));
    await waitFor(() => expect(result.current.forYou.earlier[0]?.body).toBe("We’re finding another way."));
    cards.p3 = { ...cards.p3, retrying: false, gave_up: true };
    await act(async () => { await result.current.retry(); });
    expect(result.current.forYou.earlier[0].body).toBe("Nothing else fits yet. Talk it through together in the thread.");
  });

  it("a declined card that failed once is asked for again on the next refresh", async () => {
    const cards: Record<string, Card> = {};
    const { api, calls } = inboxClient([DECLINED], cards);
    const { result } = renderHook(() => useForYou(api));
    await waitFor(() => expect(calls).toContain("/plans/p3/card"));
    expect(result.current.forYou.earlier).toEqual([]);
    cards.p3 = cardOf({ plan_id: "p3", state: "declined", retrying: true, approvals: [approval("mira", "Mira", "decline")] });
    await act(async () => { await result.current.retry(); });
    expect(result.current.forYou.earlier.map((n) => n.title)).toEqual(["Mira can’t this time"]);
  });

  it("does not say nothing needs you before the inbox has answered", async () => {
    let answer: (value: unknown) => void = () => undefined;
    const { api } = inboxClient([]);
    const get = api.get as ReturnType<typeof vi.fn>;
    const base = get.getMockImplementation()! as (path: string) => Promise<unknown>;
    // The first visit fills the screen cache, so the second one draws the thread at once while its inbox is still on the way.
    const first = render(<Thread client={api} />);
    await screen.findByRole("button", { name: "For you" });
    await waitFor(() => expect(peek(api, "thread")).toBeTruthy());
    first.unmount();
    invalidate(api, "for-you");
    get.mockImplementation(async (path: string) => path === "/me/inbox" ? new Promise((resolve) => { answer = resolve; }) : base(path));
    render(<Thread client={api} />);
    fireEvent.click(screen.getByRole("button", { name: "For you" }));
    const sheet = screen.getByRole("dialog", { name: "For you" });
    expect(within(sheet).getByRole("status", { name: "Loading" })).toBeTruthy();
    expect(within(sheet).queryByText(/Nothing right now/)).toBeNull();
    await act(async () => { answer({ items: [], running_run_id: null }); });
    expect(await within(sheet).findByText(/Nothing right now/)).toBeTruthy();
  });

  it("a failing card fetch for a declined item drops only that note and raises no thread error", async () => {
    const { api } = inboxClient([REQUEST, DECLINED]);
    const { result } = renderHook(() => ({ inbox: useForYou(api), thread: useThread(api) }));
    await waitFor(() => expect(result.current.inbox.forYou.count).toBe(1));
    await waitFor(() => expect(result.current.thread.state.status).toBe("ready"));
    expect(result.current.inbox.forYou.earlier).toEqual([]);
    expect(result.current.thread.error).toBe("");
  });

  it("Say thanks closes the sheet and fills the message box without sending", async () => {
    const frame = vi.spyOn(window, "requestAnimationFrame").mockImplementation((callback) => { callback(0); return 0; });
    const { api } = inboxClient([APPLIED]);
    render(<Thread client={api} />);
    fireEvent.click(await screen.findByRole("button", { name: "For you" }));
    fireEvent.click(await within(screen.getByRole("dialog", { name: "For you" })).findByRole("button", { name: "Say thanks" }));
    await waitFor(() => expect(screen.queryByRole("dialog", { name: "For you" })).toBeNull());
    expect((screen.getByLabelText("Message the family") as HTMLTextAreaElement).value).toBe("Thank you so much, Ravi");
    expect(api.post).not.toHaveBeenCalled();
    frame.mockRestore();
  });

  it("See the next plan scrolls without animation when reduced motion is asked for", async () => {
    const scroll = vi.fn();
    const original = Element.prototype.scrollIntoView;
    const media = window.matchMedia;
    Element.prototype.scrollIntoView = scroll;
    window.matchMedia = ((query: string) => ({ matches: query === "(prefers-reduced-motion: reduce)", addEventListener: () => undefined, removeEventListener: () => undefined })) as unknown as typeof window.matchMedia;
    try {
      const cards = { p1: cardOf({ plan_id: "p1", run_id: "r1", state: "declined", next_plan_id: "p2", approvals: [approval("mira", "Mira", "decline")] }), p2: cardOf({ plan_id: "p2", run_id: "r1" }) };
      const { api } = inboxClient([], cards, [{ ...RUN, plan_ids: ["p1", "p2"] }]);
      render(<Thread client={api} />);
      await waitFor(() => expect(document.getElementById("plan-p2")).not.toBeNull());
      fireEvent.click(await screen.findByRole("button", { name: "See the next plan" }));
      expect(scroll).toHaveBeenCalledWith({ behavior: "auto", block: "center" });
    } finally {
      Element.prototype.scrollIntoView = original;
      window.matchMedia = media;
    }
  });

  it("a failed inbox shows Try again in the sheet, and trying again brings the list", async () => {
    const { api } = inboxClient([REQUEST]);
    const get = api.get as ReturnType<typeof vi.fn>;
    const base = get.getMockImplementation()! as (path: string) => Promise<unknown>;
    let down = true;
    get.mockImplementation(async (path: string) => { if (down && path === "/me/inbox") throw new Error("down"); return base(path); });
    render(<Thread client={api} />);
    fireEvent.click(await screen.findByRole("button", { name: "For you" }));
    const sheet = screen.getByRole("dialog", { name: "For you" });
    expect(await within(sheet).findByText("Can’t load this right now.")).toBeTruthy();
    down = false;
    fireEvent.click(within(sheet).getByRole("button", { name: "Try again" }));
    expect(await within(sheet).findByText("Kofi could use a hand")).toBeTruthy();
  });

  it("the sheet keeps the inbox error after another action clears the thread error", async () => {
    const { api } = inboxClient([]);
    const get = api.get as ReturnType<typeof vi.fn>;
    const base = get.getMockImplementation()! as (path: string) => Promise<unknown>;
    // The first visit fills the screen cache, so the second one draws the thread at once.
    const first = render(<Thread client={api} />);
    await screen.findByRole("button", { name: "For you" });
    await waitFor(() => expect(peek(api, "thread")).toBeTruthy());
    first.unmount();
    invalidate(api, "for-you");
    get.mockImplementation(async (path: string) => { if (path === "/me/inbox") throw new Error("down"); return base(path); });
    const { result } = renderHook(() => ({ inbox: useForYou(api), thread: useThread(api) }));
    await waitFor(() => expect(result.current.inbox.status).toBe("error"));
    await act(async () => { await result.current.thread.loadOlder(); });
    expect(result.current.thread.error).toBe("");
    expect(result.current.inbox.status).toBe("error");
  });

  it("tapping a Needs you card closes the sheet and scrolls to the plan card", async () => {
    const frame = vi.spyOn(window, "requestAnimationFrame").mockImplementation((callback) => { callback(0); return 0; });
    const scroll = vi.fn();
    const original = Element.prototype.scrollIntoView;
    Element.prototype.scrollIntoView = scroll;
    const { api } = inboxClient([REQUEST], { p1: cardOf({ plan_id: "p1", run_id: "r1" }) }, [RUN]);
    render(<Thread client={api} />);
    await screen.findByText("Here’s a fix for Arun’s pickup.");
    await waitFor(() => expect(document.getElementById("plan-p1")).not.toBeNull());
    fireEvent.click(await screen.findByRole("button", { name: "For you, 1 needs you" }));
    fireEvent.click(within(screen.getByRole("dialog", { name: "For you" })).getByRole("button", { name: /Kofi could use a hand/ }));
    await waitFor(() => expect(screen.queryByRole("dialog", { name: "For you" })).toBeNull());
    await waitFor(() => expect(scroll).toHaveBeenCalled());
    Element.prototype.scrollIntoView = original;
    frame.mockRestore();
  });
});

describe("a retry and the newest message", () => {
  const run = (retry: boolean) => ({ kind: "run", run_id: retry ? "r2" : "r1", reporter_id: "kofi", reporter_name: "Kofi", text: "My meeting runs late", ts: retry ? "2026-12-15T12:05:00Z" : "2026-12-15T12:00:00Z", status: "done", summary: retry ? "Second go." : "First go.", plan_ids: [], ...(retry ? { retry: true } : {}) });
  function api(items: unknown[]) {
    const base = client();
    return { ...base, get: async (path: string) => {
      if (path === "/thread") return { items, next_before: null };
      if (path === "/ledger") return { people: [{ person_id: "mira", name: "Mira", covered: 0, total: 0 }] };
      if (path.startsWith("/runs/")) return { messages: [{ id: "m1", from_agent: "mira", kind: "accept", public_text: "I can." }], plans: [] };
      return base.get(path);
    } } as unknown as Api;
  }
  function Log({ source, wide }: { source: Api; wide: boolean }) {
    return <ThreadLog thread={useThread(source)} wide={wide} />;
  }
  afterEach(() => { vi.unstubAllGlobals(); });

  it.each([["phone", false], ["laptop", true]])("a retry does not repeat the sender's words on the %s", async (_name, wide) => {
    render(<Log source={api([run(false), run(true)])} wide={wide} />);
    expect(await screen.findByText("Second go.")).toBeTruthy();
    expect(screen.getByText("First go.")).toBeTruthy();
    expect(screen.getAllByText("My meeting runs late")).toHaveLength(1);
  });

  it("keeps the words of a retry whose first try is on an earlier page", async () => {
    render(<Log source={api([run(true)])} wide={false} />);
    expect(await screen.findByText("Second go.")).toBeTruthy();
    expect(screen.getByText("My meeting runs late")).toBeTruthy();
  });

  /** jsdom has no layout: heights are stubbed and the resize observer is fired by hand. */
  async function stubbed(wide: boolean) {
    let resized = () => {};
    vi.stubGlobal("ResizeObserver", class { constructor(callback: () => void) { resized = callback; } observe() {} disconnect() {} });
    const source = api([run(false)]);
    render(<Log source={source} wide={wide} />);
    await screen.findByText("First go.");
    const log = screen.getByRole("log");
    const size = { height: 500, top: 0 };
    Object.defineProperties(log, {
      scrollHeight: { get: () => size.height },
      clientHeight: { get: () => 500 },
      scrollTop: { get: () => size.top, set: (value: number) => { size.top = Math.min(value, size.height - 500); } },
    });
    return { log, size, grow: (height: number) => act(() => { size.height = height; resized(); }) };
  }

  it("stays at the newest message while plan cards load in", async () => {
    const { log, size, grow } = await stubbed(false);
    grow(900);
    expect(log.scrollTop).toBe(400);
    // A scroll event that only finds the content taller is not the person scrolling up.
    size.height = 1300; fireEvent.scroll(log); grow(1300);
    expect(log.scrollTop).toBe(800);
  });

  it("leaves the person where they are once they scroll up more than 200px", async () => {
    const { log, size, grow } = await stubbed(false);
    grow(1500);
    size.top = 900; fireEvent.scroll(log);
    grow(1800);
    expect(log.scrollTop).toBe(1300);
    size.top = 700; fireEvent.scroll(log);
    grow(2100);
    expect(log.scrollTop).toBe(700);
  });

  it("stops following when something is opened in the log, until the person is near the bottom again", async () => {
    const { log, size, grow } = await stubbed(false);
    grow(900);
    fireEvent.click(await screen.findByRole("button", { name: /How we got here/ }));
    grow(1200);
    expect(log.scrollTop).toBe(400);
    size.top = 700; fireEvent.scroll(log);
    grow(1500);
    expect(log.scrollTop).toBe(1000);
  });

  it("on the laptop it does not follow growth", async () => {
    const { log, grow } = await stubbed(true);
    grow(900);
    expect(log.scrollTop).toBe(0);
  });
});

describe("the message box", () => {
  afterEach(() => { vi.unstubAllGlobals(); });

  it("holds its frame still while it measures, and measures again when its width changes", () => {
    let resized = () => {};
    vi.stubGlobal("ResizeObserver", class { constructor(callback: () => void) { resized = callback; } observe() {} disconnect() {} });
    render(<Composer send={vi.fn(async () => {})} pending={false} offline={false} chips={[]} />);
    const box = screen.getByLabelText("Message the family") as HTMLTextAreaElement;
    const frame = box.parentElement!;
    let height = 72; let width = 300; const held: string[] = [];
    Object.defineProperty(frame, "offsetHeight", { get: () => 92 });
    Object.defineProperties(box, { scrollHeight: { get: () => { held.push(frame.style.height); return height; } }, clientWidth: { get: () => width } });
    fireEvent.change(box, { target: { value: "three lines of words" } });
    expect(held.at(-1)).toBe("92px");
    expect(frame.style.height).toBe("");
    height = 48; width = 600; act(() => resized());
    expect(box.style.height).toBe("48px");
  });

  it("grows line by line to five lines and shrinks back after sending or deleting", () => {
    render(<Composer send={vi.fn(async () => {})} pending={false} offline={false} chips={[]} />);
    const box = screen.getByLabelText("Message the family") as HTMLTextAreaElement;
    const frame = box.parentElement!;
    let height = 24;
    Object.defineProperty(box, "scrollHeight", { get: () => height });
    const type = (value: string) => fireEvent.change(box, { target: { value } });
    const oneLine = () => { expect(box.style.height).toBe(""); expect(frame.className).toContain("rounded-full"); };
    type("Hi"); oneLine();
    height = 48; type("Thank you for taking Sophie school pickup");
    expect(box.style.height).toBe("48px");
    expect(frame.className).toContain("rounded-[1.375rem]");
    expect(frame.className).not.toContain("rounded-full");
    height = 300; type("a very long note");
    expect(box.style.height).toBe("120px");
    height = 24; type(""); oneLine();
    height = 72; type("three lines of words");
    expect(box.style.height).toBe("72px");
    height = 24; fireEvent.click(screen.getByRole("button", { name: "Send" }));
    expect(box.value).toBe("");
    oneLine();
  });
});
