import { act, cleanup, fireEvent, render, renderHook, screen, waitFor, within } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { Thread } from "./Thread.tsx";
import { PlanCard } from "./PlanCard";
import { Join } from "./Join";
import { useThread } from "./useThread";
import { chipsFor } from "./Composer";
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
    closed: false, expired: false, closes_at: "2026-12-15T17:00:00-08:00", status_text: null,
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
    expect((screen.getByLabelText("Message the family") as HTMLTextAreaElement).value).toBe("I’m running late, till ");
    expect(api.post).not.toHaveBeenCalled();
    fireEvent.change(screen.getByLabelText("Message the family"), { target: { value: "Running late" } });
    fireEvent.click(screen.getByRole("button", { name: "Send" }));
    await waitFor(() => expect(api.post).toHaveBeenCalledWith("/chat", { text: "Running late" }));
    expect(await screen.findByText("Running late", { selector: "p" })).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: "Who has pickup?" }));
    await waitFor(() => expect(api.post).toHaveBeenCalledWith("/chat", { text: "Who has pickup?" }));
  });

  it("responds to offline and online events", async () => {
    render(<Thread client={client()} />);
    await screen.findByText("Tell the family what changed");
    act(() => window.dispatchEvent(new Event("offline")));
    expect(screen.getByText("You’re offline. Your messages will wait.")).toBeTruthy();
    act(() => window.dispatchEvent(new Event("online")));
    expect(screen.queryByText("You’re offline. Your messages will wait.")).toBeNull();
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
    const api = client();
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
