import { describe, expect, it } from "vitest";
import { initialThreadState, threadReducer } from "./threadModel";
import type { Card, MessageItem, RunItem } from "./threadModel";

const message = (id: string, ts: string, text = id): MessageItem => ({ kind: "message", id, person_id: "sarah", name: "Sarah", text, ts });
const run: RunItem = { kind: "run", run_id: "run", reporter_id: "sarah", reporter_name: "Sarah", text: "Running late", ts: "2026-12-15T15:00:00Z", status: "done", summary: "A fix is ready", plan_ids: ["plan"] };
const card: Card = {
  plan_id: "plan", run_id: "run", title: "You take pickup", summary: "Tomasz takes pickup",
  mine: null, others: ["Tomasz takes pickup"],
  steps: [], checked: true, fairness: { covered: 1, of: 4 },
  approvals: [
    { person_id: "tomasz", name: "Tomasz", decision: null, decided_by: null, decided_by_name: null, note: null, reason: null },
    { person_id: "ravi", name: "Ravi", decision: null, decided_by: null, decided_by_name: null, note: null, reason: null },
  ],
  my_decision: null, can_approve: true, decide_for: [{ person_id: "ravi", name: "Ravi" }],
  ready_to_apply: false, applied: false, state: "open",
  superseded: false, superseded_by: null, cancelled: false, cancelled_by_name: null, can_cancel: true,
  closed: false, expired: false, closes_at: "2026-12-15T15:00:00-08:00", closes_text: "15:00", status_text: null,
  next_plan_id: null, retrying: false, gave_up: false,
};

describe("threadReducer", () => {
  it("merges a refetched posted message by id, updates it and preserves older items", () => {
    const posted = message("posted", "2026-12-15T14:00:00Z");
    const loaded = threadReducer(initialThreadState, { type: "loaded", items: [posted, run], nextBefore: posted.ts });
    const again = threadReducer(loaded, { type: "loaded", items: [{ ...posted, text: "updated" }, run], nextBefore: posted.ts });
    expect(again.status).toBe("ready");
    expect(again.items).toHaveLength(2);
    expect(again.items[0].text).toBe("updated");
    expect(loaded.items[0].text).toBe("posted");
    const older = message("older", "2026-12-15T13:00:00Z");
    const paged = threadReducer(again, { type: "olderLoaded", items: [posted, older], nextBefore: null });
    expect(paged.items.map((item) => item.kind === "message" ? item.id : item.run_id)).toEqual(["older", "posted", "run"]);
    expect(paged.nextBefore).toBeNull();
  });

  it("updates only the decided card without mutating the previous approval", () => {
    const state = threadReducer(initialThreadState, { type: "cardLoaded", card });
    const decided = threadReducer(state, { type: "decided", planId: "plan", personId: "tomasz", decision: "approve", own: true });
    expect(decided.cards.plan.my_decision).toBe("approve");
    expect(decided.cards.plan.can_approve).toBe(false);
    expect(decided.cards.plan.approvals[0].decision).toBe("approve");
    expect(decided.cards.plan.approvals[1].decision).toBeNull();
    expect(state.cards.plan.approvals[0].decision).toBeNull();
    const declined = threadReducer({ ...state, cards: { plan: { ...card, ready_to_apply: true } } }, { type: "decided", planId: "plan", decision: "decline", own: true });
    expect(declined.cards.plan.ready_to_apply).toBe(false);
    expect(threadReducer(state, { type: "decided", planId: "unknown", decision: "approve", own: true })).toBe(state);
  });

  it("an answer for someone else updates only that approval and leaves the viewer's own state", () => {
    const state = threadReducer(initialThreadState, { type: "cardLoaded", card: { ...card, ready_to_apply: false } });
    const proxied = threadReducer(state, { type: "decided", planId: "plan", personId: "ravi", decision: "approve", own: false });
    expect(proxied.cards.plan.approvals.map((approval) => approval.decision)).toEqual([null, "approve"]);
    expect(proxied.cards.plan.decide_for).toEqual([]);
    expect(proxied.cards.plan.my_decision).toBeNull();
    expect(proxied.cards.plan.can_approve).toBe(true);
    expect(state.cards.plan.decide_for).toHaveLength(1);
    const ready = threadReducer({ ...state, cards: { plan: { ...card, ready_to_apply: true } } }, { type: "decided", planId: "plan", personId: "ravi", decision: "decline", own: false });
    expect(ready.cards.plan.ready_to_apply).toBe(true);
  });

  it("hides acknowledged controls and marks an overruled run running again", () => {
    const loaded = threadReducer(initialThreadState, { type: "loaded", items: [run], nextBefore: null });
    const acknowledged = threadReducer(loaded, { type: "thatsRight", messageId: "accept" });
    expect(acknowledged.hidden.has("accept")).toBe(true);
    expect(loaded.hidden.size).toBe(0);
    const overruled = threadReducer(acknowledged, { type: "overruled", runId: "run", messageId: "counter" });
    expect(overruled.hidden.has("counter")).toBe(true);
    expect(overruled.items[0]).toMatchObject({ status: "running", summary: null, plan_ids: [] });
    expect(loaded.items[0]).toMatchObject({ status: "done" });
  });

  it("keeps local answers and queries in client state and records offline and failure states", () => {
    const local = { id: "answer", kind: "answer" as const, text: "William", ts: "2026-12-15T15:00:00Z", cypher: "MATCH (p:Person) RETURN p.name LIMIT 1", replyTo: "question" };
    const added = threadReducer(initialThreadState, { type: "localAdded", item: local });
    const replaced = threadReducer(added, { type: "localAdded", item: { ...local, text: "Sarah" } });
    expect(replaced.local).toEqual([{ ...local, text: "Sarah" }]);
    expect(replaced.items).toEqual([]);
    expect(threadReducer(replaced, { type: "offline", offline: true }).offline).toBe(true);
    expect(threadReducer(replaced, { type: "failed" }).status).toBe("error");
    const steps = [{ id: "step", kind: "own" as const, text: "Your agent can cover" }];
    expect(threadReducer(replaced, { type: "stepsLoaded", runId: "run", steps }).steps.run).toEqual(steps);
  });
});
