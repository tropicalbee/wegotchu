import { describe, expect, it } from "vitest";
import { initialThreadState, threadReducer } from "./threadModel";
import type { Card, MessageItem, RunItem } from "./threadModel";

const message = (id: string, ts: string, text = id): MessageItem => ({ kind: "message", id, person_id: "sarah", name: "Sarah", text, ts });
const run: RunItem = { kind: "run", run_id: "run", reporter_id: "sarah", reporter_name: "Sarah", text: "Running late", ts: "2026-12-15T15:00:00Z", status: "done", summary: "A fix is ready", plan_ids: ["plan"] };
const card: Card = {
  plan_id: "plan", run_id: "run", title: "William, can you cover today?", summary: "William takes pickup",
  steps: [], checked: true, fairness: { covered: 1, of: 4 },
  approvals: [{ person_id: "william", name: "William", decision: null }],
  my_decision: null, can_approve: true, ready_to_apply: false, applied: false,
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
    const decided = threadReducer(state, { type: "decided", planId: "plan", personId: "william", decision: "approve" });
    expect(decided.cards.plan.my_decision).toBe("approve");
    expect(decided.cards.plan.can_approve).toBe(false);
    expect(decided.cards.plan.approvals[0].decision).toBe("approve");
    expect(state.cards.plan.approvals[0].decision).toBeNull();
    const declined = threadReducer({ ...state, cards: { plan: { ...card, ready_to_apply: true } } }, { type: "decided", planId: "plan", decision: "decline" });
    expect(declined.cards.plan.ready_to_apply).toBe(false);
    expect(threadReducer(state, { type: "decided", planId: "unknown", decision: "approve" })).toBe(state);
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
