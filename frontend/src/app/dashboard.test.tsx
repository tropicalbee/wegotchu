import { act, cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { Desktop } from "./Desktop";
import { FixDetail, Fixes, describeFix } from "./Fixes";
import { layoutFor } from "./layout";
import { chosenPlan, paneEdges, planTitle, planVerdict, people, type GraphData, type PlanRow, type RunDetail } from "./runModel";
import { SettingsDesktop } from "./SettingsDesktop";
import type { Api } from "./api";
import type { Card, RunItem } from "./threadModel";

afterEach(() => { cleanup(); vi.restoreAllMocks(); window.history.replaceState(null, "", "/"); });

const SEED = ["Sarah", "William", "Ellie", "Emma", "Sophie"];

// A family that is not the seed: Priya's train is late, Nikhil can take Rohan's pickup, Amira covered too often.
function family(): GraphData {
  return {
    nodes: [
      { data: { id: "priya", name: "Priya", role: "Parent", is_dependent: false, type: "Person" } },
      { data: { id: "nikhil", name: "Nikhil", role: "Partner", is_dependent: false, type: "Person" } },
      { data: { id: "amira", name: "Amira", role: "Aunt", is_dependent: false, type: "Person" } },
      { data: { id: "rohan", name: "Rohan", role: "Son", is_dependent: true, type: "Person" } },
      { data: { id: "train", title: "Train home", start: "2026-12-15T16:00:00+05:30", end: "2026-12-15T18:45:00+05:30", owner_id: "priya", type: "Commitment" } },
      { data: { id: "pickup", title: "School pickup", start: "2026-12-15T17:30:00+05:30", end: "2026-12-15T17:45:00+05:30", owner_id: "priya", type: "Commitment" } },
      { data: { id: "swim", title: "Swim class", start: "2026-12-16T18:00:00+05:30", end: "2026-12-16T19:00:00+05:30", owner_id: "amira", type: "Commitment" } },
    ],
    edges: [
      { data: { source: "pickup", target: "rohan", type: "FOR" } },
      { data: { source: "pickup", target: "priya", type: "REQUIRES", capability: "driver" } },
      { data: { source: "swim", target: "rohan", type: "FOR" } },
      { data: { source: "swim", target: "amira", type: "REQUIRES", capability: "driver" } },
    ],
  };
}

function plan(id: string, over: Partial<PlanRow>): PlanRow {
  return { plan_id: id, score: 2, valid: true, applied: false, changes: [], violations: [], rejected_for: null, rejected_person: null, approvals: [], affected_people: [], ...over };
}

function run(applied = false): RunDetail {
  return {
    run_id: "r1", status: "done", mode: "graph", provider: "groq", model: "m",
    disruption: { text: "My train is 75 minutes late", kind: "extend", new_start: null, new_end: "2026-12-15T18:45:00+05:30", commitment_id: "train", title: "Train home" },
    breaks: [
      { commitment_id: "pickup", title: "School pickup", hop: 1, reason: "time_conflict" },
      { commitment_id: "pickup", title: "School pickup", hop: 1, reason: "unattended_dependent" },
    ],
    messages: [
      { id: "m1", ts: "2026-12-15T16:40:00+05:30", from_agent: "coordinator", to_agent: "nikhil", kind: "request", public_text: "Can you take the pickup?", commitment_id: "pickup" },
      { id: "m2", ts: "2026-12-15T16:41:00+05:30", from_agent: "nikhil", to_agent: "coordinator", kind: "accept", public_text: "Yes, I'm free from 17:00", commitment_id: "pickup" },
    ],
    plans: [
      plan("p1", { applied, changes: [{ kind: "reassign", commitment_id: "pickup", new_start: null, new_end: null, to_person_id: "nikhil" }], approvals: applied ? [{ person_id: "nikhil", decision: "approve" }] : [] }),
      plan("p2", { score: 9, rejected_for: "fairness", rejected_person: "amira", changes: [{ kind: "reassign", commitment_id: "pickup", new_start: null, new_end: null, to_person_id: "amira" }] }),
      plan("p3", { valid: false, violations: [{ rule: "capability_missing", message: "Rohan can't drive" }], changes: [{ kind: "reassign", commitment_id: "pickup", new_start: null, new_end: null, to_person_id: "rohan" }] }),
    ],
  };
}

const item: RunItem = { kind: "run", run_id: "r1", reporter_id: "priya", reporter_name: "Priya", text: "My train is 75 minutes late", ts: "2026-12-15T16:39:00+05:30", status: "done", summary: "We’ve got Rohan’s pickup.", plan_ids: ["p1"] };

function card(applied = false): Card {
  return {
    plan_id: "p1", run_id: "r1", title: "Rohan’s pickup is covered", summary: "Nikhil takes the 17:30 school pickup.",
    mine: null, others: ["Nikhil takes the 17:30 school pickup"],
    steps: [{ time: "17:30", text: "Nikhil picks up Rohan" }], checked: true, fairness: null,
    approvals: [{ person_id: "nikhil", name: "Nikhil", decision: applied ? "approve" : null, decided_by: null, decided_by_name: null, note: null, reason: null }],
    my_decision: null, can_approve: false, decide_for: [], ready_to_apply: false, applied, state: applied ? "applied" : "open",
    superseded: false, superseded_by: null, cancelled: false, cancelled_by_name: null, can_cancel: false,
    closed: false, expired: false, closes_at: "2026-12-15T17:00:00+05:30", closes_text: "17:00", status_text: null,
    next_plan_id: null, retrying: false, gave_up: false,
  };
}

function client(state: { applied: boolean }) {
  const get = vi.fn(async (path: string) => {
    if (path === "/me") return { person_id: "priya", name: "Priya", admin: true, household_name: "The Patels" };
    if (path === "/household/graph") {
      // After apply the household graph itself holds the new REQUIRES link.
      const graph = family();
      if (state.applied) graph.edges[1].data.target = "nikhil";
      return graph;
    }
    if (path.startsWith("/thread")) return { items: [item], next_before: null };
    if (path === "/me/inbox") return { items: [] };
    if (path === "/ledger") return { people: [{ person_id: "priya", name: "Priya", covered: 0, total: 2 }, { person_id: "nikhil", name: "Nikhil", covered: 1, total: 2 }] };
    if (path === "/runs/r1") return run(state.applied);
    if (path === "/plans/p1/card") return card(state.applied);
    if (path === "/runs/r1/why/amira") return { path_text: "Amira covered 3 of the last 4, so the plan leaning on her was turned down.", rows: [] };
    if (path === "/me/calendar-link") return { connected: true, host: "calendar.example.org", last_synced_at: new Date(Date.now() - 12 * 60000).toISOString(), last_error: null };
    if (path === "/me/commitments") return { commitments: [{ source: "manual" }, { source: "ics" }] };
    if (path === "/me/notes") return { notes: [{}, {}] };
    if (path === "/google/status") return { configured: false, connected: false };
    if (path === "/me/devices") return [
      { id: "d1", created_at: "2026-12-01T10:00:00Z", last_used_at: new Date().toISOString(), current: true },
      { id: "d2", created_at: "2026-11-23T10:00:00Z", last_used_at: "2026-12-14T08:12:00Z", current: false },
    ];
    throw new Error(`Unexpected route ${path}`);
  });
  const post = vi.fn(async () => ({}));
  const remove = vi.fn(async () => undefined);
  const signOut = vi.fn(async () => undefined);
  const stream = vi.fn(() => new Promise<void>(() => undefined));
  return { api: { get, post, remove, signOut, stream, token: () => "token" } as unknown as Api, get, post, remove, signOut };
}

describe("layout", () => {
  it("splits phone, tablet and desktop at 768 and 1280", () => {
    expect(layoutFor(767)).toBe("phone");
    expect(layoutFor(768)).toBe("tablet");
    expect(layoutFor(1279)).toBe("tablet");
    expect(layoutFor(1280)).toBe("desktop");
  });
});

describe("run model", () => {
  it("picks the best plan nobody turned down, and the applied one once it is applied", () => {
    expect(chosenPlan(run())?.plan_id).toBe("p1");
    const detail = run();
    detail.plans = [detail.plans![1], plan("p9", { score: 1, valid: false }), plan("p4", { score: 3 })];
    expect(chosenPlan(detail)?.plan_id).toBe("p4");
  });

  it("says each plan in words and why it won or lost", () => {
    const detail = run();
    const list = people(family());
    expect(planTitle(detail.plans![0], family())).toBe("School pickup to Nikhil");
    expect(planVerdict(detail.plans![0], chosenPlan(detail), list)).toEqual({ text: "Chosen", ok: true });
    expect(planVerdict(detail.plans![1], chosenPlan(detail), list)).toEqual({ text: "Unfair: leans on Amira again", ok: false });
    expect(planVerdict(detail.plans![2], chosenPlan(detail), list)).toEqual({ text: "Rohan can't drive", ok: false });
  });

  it("draws the run's day only, broken before the fix and fixed after it is applied", () => {
    const open = paneEdges(family(), run(false), "2026-12-15");
    expect(open).toHaveLength(2);
    expect(open).toContainEqual(expect.objectContaining({ from: "priya", to: "rohan", label: "School pickup 17:30", state: "broken", hop: 1 }));
    expect(open).toContainEqual(expect.objectContaining({ from: "nikhil", to: "rohan", label: "School pickup 17:30", state: "planned" }));
    const noPlan = run(false);
    noPlan.plans = [];
    expect(paneEdges(family(), noPlan, "2026-12-15")[0]).toMatchObject({ state: "broken", hop: 1 });
    const done = family();
    done.edges[1].data.target = "nikhil";
    expect(paneEdges(done, run(true), "2026-12-15")[0]).toMatchObject({ from: "nikhil", state: "fixed" });
  });

  it("describes a fix as who it fell to, who took it, and for whom", () => {
    const fix = describeFix(item, run(false), card(false), family());
    expect(fix).toMatchObject({ status: "waiting", waiting: ["Nikhil"], title: "Rohan’s pickup is covered" });
    expect(fix.repair).toMatchObject({ from: "Priya", to: "Nikhil", forWhom: "Rohan", edge: "School pickup 17:30" });
    expect(describeFix(item, run(true), card(true), family()).status).toBe("fixed");
    expect(describeFix({ ...item, plan_ids: [] }, { ...run(), plans: [] }, null, family())).toMatchObject({ status: "open", repair: null });
    // A run started outside the thread has no reporter: the person whose plan changed said it.
    expect(describeFix({ ...item, reporter_id: null, reporter_name: null }, run(), card(), family())).toMatchObject({ by: "Priya", byId: "priya" });
  });
});

describe("laptop dashboard", () => {
  it("renders the thread, the plan card's approvals and the sandbox plans from the API", async () => {
    const { api } = client({ applied: false });
    render(<Desktop client={api} />);
    expect(await screen.findByText("Rohan’s pickup is covered")).toBeTruthy();
    expect(screen.getByText("Waiting for Nikhil.")).toBeTruthy();
    expect(screen.queryByText("Waiting on 1")).toBeNull();
    expect(screen.queryByRole("list", { name: "Who has said yes" })).toBeNull();
    const pane = screen.getByRole("complementary", { name: "Household graph" });
    expect(await within(pane).findByText("School pickup to Nikhil")).toBeTruthy();
    expect(within(pane).getByText("Unfair: leans on Amira again")).toBeTruthy();
    expect(within(pane).getByText("School pickup 17:30: Priya for Rohan, broken, hop 1")).toBeTruthy();
    expect(within(pane).getByText("School pickup 17:30: Nikhil for Rohan, proposed")).toBeTruthy();
    expect(screen.getByText("groq")).toBeTruthy();
    for (const name of SEED) expect(screen.queryByText(new RegExp(name))).toBeNull();
  });

  it("shows the same link fixed once the plan is applied", async () => {
    const state = { applied: true };
    const { api } = client(state);
    render(<Desktop client={api} />);
    const pane = screen.getByRole("complementary", { name: "Household graph" });
    expect(await within(pane).findByText("School pickup 17:30: Nikhil for Rohan, fixed")).toBeTruthy();
    expect(within(pane).getByText("Applied")).toBeTruthy();
  });
});

describe("fixes", () => {
  it("lists the open fix with who it waits on and opens it", async () => {
    const { api } = client({ applied: false });
    render(<Fixes client={api} />);
    expect(await screen.findByText(/Waiting on Nikhil/)).toBeTruthy();
    expect(screen.getByText("1 waiting on an answer")).toBeTruthy();
    expect(screen.getByRole("img", { name: "Priya could no longer do it; Nikhil is asked to cover for Rohan" })).toBeTruthy();
    fireEvent.click(screen.getByRole("link", { name: /Rohan’s pickup is covered/ }));
    expect(window.location.pathname).toBe("/app/fixes/r1");
  });

  it("files an applied fix under Fixed", async () => {
    const { api } = client({ applied: true });
    render(<Fixes client={api} />);
    expect(await screen.findByText("Fixed")).toBeTruthy();
    expect(await screen.findByText("Nikhil’s agent said yes")).toBeTruthy();
  });

  it("shows one fix in full and answers why not someone from the graph", async () => {
    const { api, get } = client({ applied: false });
    render(<FixDetail client={api} runId="r1" />);
    expect(await screen.findByText("School pickup: clashes with the new times; no one would be there")).toBeTruthy();
    expect(screen.getByText("Broken")).toBeTruthy();
    expect(screen.getByText("Yes, I'm free from 17:00")).toBeTruthy();
    expect(await screen.findByText("Rohan’s pickup is covered")).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: "Why not Amira?" }));
    expect(await screen.findByText(/Amira covered 3 of the last 4/)).toBeTruthy();
    expect(get).toHaveBeenCalledWith("/runs/r1/why/amira");
    expect(screen.queryByRole("button", { name: "Why not Nikhil?" })).toBeNull();
  });
});

describe("laptop settings", () => {
  it("reads the member's own settings and signs a device out", async () => {
    const { api, remove } = client({ applied: false });
    render(<SettingsDesktop client={api} />);
    expect(await screen.findByText("Priya, Parent, admin of The Patels")).toBeTruthy();
    expect(screen.getByText("calendar.example.org, synced 12 min ago")).toBeTruthy();
    expect(screen.queryByText("Google Calendar")).toBeNull();
    fireEvent.click(screen.getByRole("button", { name: "Sign out" }));
    await waitFor(() => expect(remove).toHaveBeenCalledWith("/me/devices/d2"));
    await waitFor(() => expect(screen.queryByRole("button", { name: "Sign out" })).toBeNull());
  });

  it("signs this computer out through the api and leaves", async () => {
    const { api, signOut } = client({ applied: false });
    render(<SettingsDesktop client={api} />);
    fireEvent.click(await screen.findByRole("button", { name: /Sign out of this computer/ }));
    // An admin is asked about the recovery code first.
    expect(signOut).not.toHaveBeenCalled();
    fireEvent.click(await screen.findByRole("button", { name: "Sign out" }));
    await waitFor(() => expect(signOut).toHaveBeenCalled());
    await waitFor(() => expect(window.location.pathname).toBe("/app/signed-out"));
  });
});

describe("For you on a laptop", () => {
  const APPLIED = { kind: "plan_applied", run_id: "r0", plan_id: "p0", reporter_id: "priya", reporter_name: "Priya", title: "Swim class is covered", summary: "Nikhil takes Swim class at 18:00", mine: null, applied_at: "2026-12-15T10:00:00+05:30", taker_id: "nikhil", taker_name: "Nikhil" };
  const toggle = () => screen.getByRole("button", { name: "For you" });
  const panel = () => screen.queryByRole("dialog", { name: "For you" });
  const box = () => screen.getByLabelText("Message the family") as HTMLTextAreaElement;
  /** A mouse press as the browser sends it: pointer down, focus moves, then the click. Radix arms its outside listener a tick late. */
  async function press(element: HTMLElement) {
    await act(async () => { await new Promise((resolve) => setTimeout(resolve, 5)); });
    fireEvent.pointerDown(element);
    act(() => element.focus());
    fireEvent.click(element);
    await act(async () => { await new Promise((resolve) => setTimeout(resolve, 40)); });
  }
  async function desktop() {
    const { api, get, post } = client({ applied: false });
    const base = get.getMockImplementation()!;
    get.mockImplementation(async (path: string) => path === "/me/inbox" ? { items: [APPLIED], running_run_id: null } as never : base(path));
    render(<Desktop client={api} />);
    await screen.findByText("My train is 75 minutes late");
    return { post };
  }

  it("the bell opens the right-edge panel and closes it again", async () => {
    await desktop();
    await press(toggle());
    expect(panel()?.className).toContain("w-[24.5rem]");
    expect(toggle().getAttribute("aria-expanded")).toBe("true");
    await press(toggle());
    expect(panel()).toBeNull();
    await press(toggle());
    expect(panel()).not.toBeNull();
    for (const name of SEED) expect(document.body.textContent).not.toContain(name);
  });

  it("moving focus back to the bell leaves the panel open, so Enter closes it", async () => {
    await desktop();
    await press(toggle());
    await act(async () => { toggle().focus(); await new Promise((resolve) => setTimeout(resolve, 5)); });
    expect(panel()).not.toBeNull();
    // Enter on a button reaches the page as a click with no pointer before it.
    await act(async () => { toggle().click(); await new Promise((resolve) => setTimeout(resolve, 5)); });
    expect(panel()).toBeNull();
  });

  it("a click into the message box closes the panel and keeps the focus there", async () => {
    await desktop();
    await press(toggle());
    await press(box());
    expect(panel()).toBeNull();
    expect(document.activeElement).toBe(box());
  });

  it("Close gives the focus back to the bell", async () => {
    await desktop();
    await press(toggle());
    await press(within(panel()!).getByRole("button", { name: "Close" }));
    expect(panel()).toBeNull();
    expect(document.activeElement).toBe(toggle());
  });

  it("Say thanks closes the panel and leaves the draft focused in the message box, unsent", async () => {
    const { post } = await desktop();
    await press(toggle());
    await press(within(panel()!).getByRole("button", { name: "Say thanks" }));
    expect(panel()).toBeNull();
    expect(box().value).toBe("Thank you so much, Nikhil");
    expect(document.activeElement).toBe(box());
    expect(post).not.toHaveBeenCalled();
  });
});
