import { cleanup, render, screen, within } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { CompareRun } from "./CompareRun";
import { compareModel } from "./compareModel";
import type { GraphData, RunDetail, PlanRow } from "./runModel";
import type { Api } from "./api";

afterEach(cleanup);

const household: GraphData = {
  nodes: [
    { data: { id: "nikhil", type: "Person", name: "Nikhil" } },
    { data: { id: "priya", type: "Person", name: "Priya" } },
    { data: { id: "ride", type: "Commitment", title: "School pickup", owner_id: "priya" } },
    { data: { id: "clinic", type: "Commitment", title: "Clinic appointment", owner_id: "priya" } },
    { data: { id: "gym", type: "Commitment", title: "Gym", owner_id: "priya" } },
  ],
  edges: [],
};

const plan: PlanRow = {
  plan_id: "plan", score: 2, valid: true, applied: false,
  changes: [{ kind: "reassign", commitment_id: "ride", to_person_id: "nikhil", new_start: null, new_end: null }],
  violations: [], rejected_for: null, rejected_person: null, approvals: [], affected_people: [],
};
const graph = {
  run_id: "graph", status: "done", provider: "mock", model: "recorded", baseline_run_id: "flat",
  disruption: { text: "Priya's train is delayed", kind: null, new_start: null, new_end: null, commitment_id: "train", title: "Train" },
  plans: [plan],
};
const baseline: RunDetail = {
  run_id: "flat", status: "done", provider: "mock", model: "recorded",
  plans: [{ ...plan, valid: false, violations: [{ rule: "double_booking", message: "The ride overlaps work" }] }],
};

describe("compareModel", () => {
  it("marks a baseline that answered with no changes", () => {
    const side = compareModel(graph, { ...baseline, plans: [] }, household).sides[0];
    expect(side).toMatchObject({ mode: "baseline", nothing: true, changes: [], rules: [] });
  });

  it("maps all five checks and messages from the first plan, without assuming the graph wins", () => {
    const sides = compareModel(graph, baseline, household).sides;
    const flat = sides.find((side) => side.mode === "baseline");
    const connected = sides.find((side) => side.mode === "graph");
    expect(flat && !("missing" in flat) && flat.rules.find((rule) => rule.id === "double_booking")).toEqual({
      id: "double_booking", label: "No double booking", ok: false, note: "The ride overlaps work",
    });
    expect(connected && !("missing" in connected) && connected.rules).toHaveLength(5);
    expect(connected && !("missing" in connected) && connected.rules.every((rule) => rule.ok)).toBe(true);
    expect(connected && !("missing" in connected) && connected.changes).toEqual(["School pickup to Nikhil"]);
    const reversed = compareModel({ ...graph, plans: baseline.plans }, { ...baseline, plans: [plan] }, household).sides;
    const failedGraph = reversed.find((side) => side.mode === "graph");
    expect(failedGraph && !("missing" in failedGraph) && failedGraph.rules[0].ok).toBe(false);
  });

  it("represents a missing baseline explicitly", () => {
    expect(compareModel(graph, null, household).sides).toContainEqual({ mode: "baseline", missing: true });
  });

  it("words each change using household people and commitments", () => {
    const run: RunDetail = { ...graph, plans: [{ ...plan, changes: [
      ...plan.changes,
      { kind: "move", commitment_id: "clinic", new_start: "2026-12-15T16:30:00-08:00", new_end: "2026-12-15T17:15:00-08:00", to_person_id: null },
      { kind: "drop", commitment_id: "gym", new_start: null, new_end: null, to_person_id: null },
    ] }] };
    const side = compareModel(run, null, household).sides.find((side) => side.mode === "graph");
    expect(side && !("missing" in side) && side.changes).toEqual([
      "School pickup to Nikhil", "Clinic appointment to 16:30", "Priya skips Gym",
    ]);
  });
});

it("fetches the latest thread run and renders its real comparison", async () => {
  const get = vi.fn(async (path: string) => {
    if (path === "/thread") return { items: [
      { kind: "run", run_id: "older", ts: "2026-12-14T10:00:00Z" },
      { kind: "run", run_id: "graph", ts: "2026-12-15T10:00:00Z" },
    ] };
    if (path === "/runs/graph") return graph;
    if (path === "/runs/flat") return baseline;
    if (path === "/household/graph") return household;
    throw new Error(`Unexpected ${path}`);
  });
  render(<CompareRun client={{ get } as unknown as Api} />);
  const flat = await screen.findByRole("region", { name: "A family calendar AI" });
  expect(within(flat).getByText("The ride overlaps work")).toBeTruthy();
  expect(within(flat).getByText("Broken")).toBeTruthy();
  expect(within(flat).getByText("No double booking")).toBeTruthy();
  const connected = screen.getByRole("region", { name: "wegotchu" });
  expect(within(connected).getAllByLabelText("Pass")).toHaveLength(5);
  expect(within(connected).getByText("School pickup to Nikhil")).toBeTruthy();
  expect(screen.getByRole("heading", { level: 1 }).textContent).toBe("Priya's train is delayed");
  expect(document.body.textContent).not.toMatch(/Sarah|William|Ellie|Emma|Sophie/);
  expect(get).not.toHaveBeenCalledWith("/runs/older");
  expect(get.mock.calls.filter(([path]) => path === "/household/graph")).toHaveLength(1);
});

it("shows a missing baseline for a specific run without fetching the thread", async () => {
  const get = vi.fn(async (path: string) => path === "/household/graph" ? household : { ...graph, baseline_run_id: null });
  render(<CompareRun client={{ get } as unknown as Api} runId="graph" />);
  expect(await screen.findByText("No baseline for this run")).toBeTruthy();
  expect(get.mock.calls).toEqual([["/runs/graph"], ["/household/graph"]]);
});
