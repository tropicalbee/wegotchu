import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { cardFace } from "./planFace";
import type { Approval, Card } from "./threadModel";

// The fixtures close on 15 Dec; answer times name the day when that is not today.
beforeEach(() => vi.setSystemTime(new Date("2026-12-15T18:00:00Z")));
afterEach(() => vi.useRealTimers());

const approval = (person_id: string, name: string, decision: Approval["decision"] = null, reason: string | null = null): Approval => ({ person_id, name, decision, decided_by: null, decided_by_name: null, note: null, reason });

/** A full open card for Priya with Kofi and Ravi affected; each test overrides what it needs. */
function cardOf(overrides: Partial<Card> = {}): Card {
  return {
    plan_id: "plan", run_id: "run", title: "You take Arun’s pickup", summary: "Priya takes Arun’s pickup",
    mine: "Take Arun’s pickup at 15:30", others: ["Swim club moves to 17:45"],
    steps: [], checked: true, fairness: null,
    approvals: [approval("priya", "Priya"), approval("kofi", "Kofi", "approve"), approval("ravi", "Ravi")],
    my_decision: null, can_approve: true, decide_for: [],
    ready_to_apply: false, applied: false, state: "open",
    superseded: false, superseded_by: null, cancelled: false, cancelled_by_name: null, can_cancel: true,
    closed: false, expired: false, closes_at: "2026-12-15T15:00:00-08:00", closes_text: "15:00", status_text: null,
    next_plan_id: null, retrying: false, gave_up: false,
    ...overrides,
  };
}
const SEED = ["Sarah", "William", "Ellie", "Emma", "Sophie"];

describe("cardFace", () => {
  it("open: asks for a decision and names who already said yes", () => {
    const card = cardOf();
    const result = cardFace(card, "priya");
    expect(result).toMatchObject({ face: "open", status: "Kofi said yes. Answer by 15:00.", action: { kind: "decide" }, tone: "normal", busy: false, alert: false, ended: false, details: true });
    expect(result.title).toBe(card.title);
    const alone = cardFace(cardOf({ approvals: [approval("priya", "Priya"), approval("kofi", "Kofi")] }), "priya");
    expect(alone.status).toBe("Answer by 15:00.");
    const two = cardFace(cardOf({ approvals: [approval("priya", "Priya"), approval("kofi", "Kofi", "approve"), approval("ravi", "Ravi", "approve")] }), "priya");
    expect(two.status).toBe("Kofi and Ravi said yes. Answer by 15:00.");
  });

  it("saving: ctx.pending keeps the sentence and marks the card busy", () => {
    expect(cardFace(cardOf(), "priya", { pending: true })).toMatchObject({ face: "open", busy: true, status: "Kofi said yes. Answer by 15:00.", action: { kind: "decide" } });
  });

  it("failed: ctx.failed replaces the sentence with the alert and keeps the same action", () => {
    expect(cardFace(cardOf(), "priya", { failed: true })).toMatchObject({ face: "open", alert: true, status: "Couldn’t save your answer. Check your connection and try again.", action: { kind: "decide" } });
  });

  it("waiting: the viewer said yes and others are pending", () => {
    const card = cardOf({ my_decision: "approve", can_approve: false, approvals: [approval("priya", "Priya", "approve"), approval("kofi", "Kofi"), approval("ravi", "Ravi")] });
    expect(cardFace(card, "priya")).toMatchObject({ face: "waiting", status: "You said yes. Waiting for Kofi and Ravi.", action: { kind: "none" } });
    const nobody = cardOf({ my_decision: "approve", can_approve: false, approvals: [approval("priya", "Priya", "approve")] });
    expect(cardFace(nobody, "priya").status).toBe("You said yes. Waiting for the others.");
  });

  it("waiting: a viewer who cannot approve sees the server sentence when it has one, else who is pending", () => {
    const base = cardOf({ can_approve: false, approvals: [approval("kofi", "Kofi"), approval("ravi", "Ravi")] });
    expect(cardFace(base, "priya").status).toBe("Waiting for Kofi and Ravi.");
    expect(cardFace({ ...base, status_text: "No one in this household can answer for this plan. It closes at 15:00." }, "priya").status).toBe("No one in this household can answer for this plan. It closes at 15:00.");
    expect(cardFace({ ...base, approvals: [] }, "priya").status).toBe("Waiting for the others.");
  });

  it("proxy: a viewer who said yes can answer for someone who has not joined", () => {
    const card = cardOf({ my_decision: "approve", can_approve: false, decide_for: [{ person_id: "ravi", name: "Ravi" }] });
    expect(cardFace(card, "priya")).toMatchObject({ face: "proxy", status: "You said yes. Ravi hasn’t joined yet, so you can answer for them.", action: { kind: "answerFor", person_id: "ravi", name: "Ravi" } });
  });

  it("proxy: a viewer who is not affected can still answer for them", () => {
    const card = cardOf({ my_decision: null, can_approve: false, decide_for: [{ person_id: "ravi", name: "Ravi" }, { person_id: "kofi", name: "Kofi" }] });
    expect(cardFace(card, "arun")).toMatchObject({ face: "proxy", status: "Ravi hasn’t joined yet, so you can answer for them.", action: { kind: "answerFor", person_id: "ravi", name: "Ravi" } });
  });

  it("a viewer who still has their own open decision gets the decision, not the proxy", () => {
    const card = cardOf({ decide_for: [{ person_id: "ravi", name: "Ravi" }] });
    expect(cardFace(card, "priya")).toMatchObject({ face: "open", action: { kind: "decide" } });
  });

  it("ready: everyone said yes offers Update calendars", () => {
    expect(cardFace(cardOf({ ready_to_apply: true, can_approve: false, my_decision: "approve" }), "priya")).toMatchObject({ face: "ready", status: "Everyone said yes.", action: { kind: "update" } });
  });

  it("applied: done, with the check tone and no action", () => {
    expect(cardFace(cardOf({ applied: true, state: "applied", can_approve: false }), "priya")).toMatchObject({ face: "applied", status: "Done. The family calendar is updated.", tone: "done", action: { kind: "none" }, ended: false });
  });

  it("an applied card that also has gave_up is still applied", () => {
    expect(cardFace(cardOf({ applied: true, gave_up: true, retrying: true, next_plan_id: "other", cancelled: true }), "priya").face).toBe("applied");
  });

  it("declined by you: says so and waits, quietly", () => {
    const card = cardOf({ my_decision: "decline", can_approve: false, state: "open", approvals: [approval("priya", "Priya", "decline"), approval("kofi", "Kofi")] });
    expect(cardFace(card, "priya")).toMatchObject({ face: "declined", status: "You can’t this time. We’re finding another way.", tone: "quiet", action: { kind: "none" }, details: true, spinner: true });
  });

  it("declined and the retry is over: no spinner, for the others and for the decliner", () => {
    const card = cardOf({ state: "declined", can_approve: false, approvals: [approval("priya", "Priya"), approval("kofi", "Kofi", "decline")] });
    expect(cardFace(card, "priya")).toMatchObject({ face: "declined", status: "Kofi can’t this time. We tried again below.", tone: "quiet", action: { kind: "none" }, details: true, spinner: false });
    expect(cardFace({ ...card, my_decision: "decline" }, "kofi")).toMatchObject({ face: "declined", status: "You can’t this time. We tried again below." });
  });

  it("retrying after someone else said no: names them, no chevron", () => {
    const card = cardOf({ state: "declined", can_approve: false, retrying: true, approvals: [approval("priya", "Priya"), approval("kofi", "Kofi", "decline", "I have a work call")] });
    expect(cardFace(card, "priya")).toMatchObject({ face: "retrying", status: "Kofi can’t this time. We’re finding another way.", details: false, tone: "quiet" });
    expect(cardFace({ ...card, state: "open" }, "priya").face).toBe("retrying");
  });

  it("next: another plan is ready to see", () => {
    const card = cardOf({ next_plan_id: "plan-2", state: "declined", approvals: [approval("priya", "Priya"), approval("kofi", "Kofi", "decline")] });
    expect(cardFace(card, "priya")).toMatchObject({ face: "next", status: "Kofi can’t this time. There’s another way.", action: { kind: "next", plan_id: "plan-2" }, tone: "quiet" });
  });

  it("gave up: names the decliner, or says You, and has no chevron", () => {
    const card = cardOf({ gave_up: true, state: "declined", approvals: [approval("priya", "Priya"), approval("kofi", "Kofi", "decline")] });
    expect(cardFace(card, "priya")).toMatchObject({ face: "gaveup", status: "Kofi can’t this time, and nothing else fits yet. Talk it through below.", details: false, action: { kind: "none" } });
    const mine = cardOf({ gave_up: true, my_decision: "decline", approvals: [approval("priya", "Priya", "decline")] });
    expect(cardFace(mine, "priya").status).toBe("You can’t this time, and nothing else fits yet. Talk it through below.");
  });

  it("closed: always the same sentence, whatever the server wrote", () => {
    const card = cardOf({ closed: true, expired: true, state: "closed", can_approve: false, status_text: "No answer came in time. This plan is closed." });
    expect(cardFace(card, "priya")).toMatchObject({ face: "closed", status: "Closed. No one answered in time.", ended: true, summary: null, tone: "quiet", action: { kind: "none" } });
    expect(cardFace(cardOf({ state: "rejected", can_approve: false }), "priya")).toMatchObject({ face: "closed", status: "This plan didn’t work out." });
  });

  it("failed never overwrites a face that has no action to retry", () => {
    const closed = cardOf({ closed: true, state: "closed", can_approve: false });
    expect(cardFace(closed, "priya", { failed: true })).toMatchObject({ face: "closed", status: "Closed. No one answered in time.", alert: false });
    const waiting = cardOf({ my_decision: "approve", can_approve: false });
    expect(cardFace(waiting, "priya", { failed: true })).toMatchObject({ face: "waiting", alert: false });
    expect(cardFace(waiting, "priya", { failed: true }).status).toContain("You said yes.");
    const ready = cardOf({ ready_to_apply: true, can_approve: false, my_decision: "approve" });
    expect(cardFace(ready, "priya", { failed: true })).toMatchObject({ face: "ready", status: "Everyone said yes.", alert: false });
  });

  it("superseded: another plan was used", () => {
    expect(cardFace(cardOf({ superseded: true, superseded_by: "plan-2", state: "superseded", can_approve: false }), "priya")).toMatchObject({ face: "superseded", status: "Another plan was used.", ended: true, summary: null });
  });

  it("cancelled: names who cancelled, or falls back", () => {
    const card = cardOf({ cancelled: true, state: "cancelled", can_approve: false, cancelled_by_name: "Kofi" });
    expect(cardFace(card, "priya")).toMatchObject({ face: "cancelled", status: "Kofi cancelled this plan.", ended: true, summary: null });
    expect(cardFace({ ...card, cancelled_by_name: null }, "priya").status).toBe("This plan was cancelled.");
  });

  it("precedence: cancelled beats closed, closed beats gave up, gave up beats next", () => {
    expect(cardFace(cardOf({ cancelled: true, closed: true }), "priya").face).toBe("cancelled");
    expect(cardFace(cardOf({ closed: true, gave_up: true }), "priya").face).toBe("closed");
    expect(cardFace(cardOf({ gave_up: true, next_plan_id: "x", approvals: [approval("kofi", "Kofi", "decline")] }), "priya").face).toBe("gaveup");
  });

  it("shows the server's words for the answer time, not one worked out from closes_at", () => {
    expect(cardFace(cardOf({ closes_text: "Thu 09:00" }), "priya").status).toBe("Kofi said yes. Answer by Thu 09:00.");
    expect(cardFace(cardOf({ closes_text: null }), "priya").status).toBe("Kofi said yes. Your answer is needed.");
  });

  it("the summary is mine then others, a null mine shows only others, an empty list falls back", () => {
    expect(cardFace(cardOf(), "priya").summary).toBe("Take Arun’s pickup at 15:30. Swim club moves to 17:45.");
    expect(cardFace(cardOf({ mine: null }), "priya").summary).toBe("Swim club moves to 17:45.");
    expect(cardFace(cardOf({ mine: null, others: [] }), "priya").summary).toBe("Priya takes Arun’s pickup");
  });

  it("is total and pure, and never prints a seed name", () => {
    const cards = [cardOf(), cardOf({ can_approve: false, approvals: [] }), cardOf({ approvals: [], decide_for: [], can_approve: false, my_decision: "approve" })];
    for (const card of cards) {
      const first = cardFace(card, "nobody");
      expect(cardFace(card, "nobody")).toEqual(first);
      for (const name of SEED) expect(JSON.stringify(first)).not.toContain(name);
    }
  });
});
