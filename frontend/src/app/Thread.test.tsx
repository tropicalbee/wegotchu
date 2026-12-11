import { act, cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { Thread } from "./Thread.tsx";
import { PlanCard } from "./PlanCard";
import { Join } from "./Join";
import { chipsFor } from "./Composer";
import type { Api } from "./api";
import type { Card } from "./threadModel";

afterEach(cleanup);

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
    const card: Card = { plan_id: "plan", run_id: "run", title: "William, can you cover today?", summary: "William takes pickup", steps: [], checked: true, fairness: null, approvals: [], my_decision: null, can_approve: false, ready_to_apply: false, applied: false };
    const actions = { approve: vi.fn(), decline: vi.fn(), apply: vi.fn(), download: vi.fn() };
    const view = render(<PlanCard card={card} {...actions} />);
    expect(screen.queryByRole("button", { name: "Approve" })).toBeNull();
    view.rerender(<PlanCard card={{ ...card, can_approve: true }} {...actions} />);
    fireEvent.click(screen.getByRole("button", { name: "Approve" }));
    expect(actions.approve).toHaveBeenCalledWith("plan");
  });

  it("renders a whole thread from the server with names outside the seed", async () => {
    const SEED = ["Sarah", "William", "Ellie", "Emma", "Sophie"];
    const card: Card = { plan_id: "p1", run_id: "r1", title: "Priya, can you cover today?", summary: "Priya takes the school pickup", steps: [{ time: "17:30", text: "School pickup, was 18:00" }], checked: true, fairness: { covered: 2, of: 5 }, approvals: [{ person_id: "priya", name: "Priya", decision: null }, { person_id: "tomasz", name: "Tomasz", decision: "approve" }], my_decision: null, can_approve: true, ready_to_apply: false, applied: false };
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
    expect(await screen.findByText("Priya, can you cover today?")).toBeTruthy();
    expect(screen.getByRole("button", { name: "Approve" })).toBeTruthy();
    expect(screen.getByRole("button", { name: "Why not Tomasz?" })).toBeTruthy();
    fireEvent.click(await screen.findByRole("button", { name: /How we got here/ }));
    expect(await screen.findByText("Tomasz’s agent")).toBeTruthy();
    expect(screen.getByText(/not Keiko again, Keiko covered 0 of the last 5/)).toBeTruthy();
    for (const name of SEED) expect(view.container.textContent).not.toContain(name);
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
