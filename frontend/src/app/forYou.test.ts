import { describe, expect, it } from "vitest";
import { buildForYou, dayLabel, type ForYouInput, type InboxItem } from "./forYou";
import type { Approval, Card } from "./threadModel";

const SEED_NAMES = ["Sarah", "William", "Ellie", "Emma", "Sophie"];
const approval = (person_id: string, name: string, decision: Approval["decision"] = null, reason: string | null = null): Approval => ({ person_id, name, decision, decided_by: null, decided_by_name: null, note: null, reason });
function cardOf(overrides: Partial<Card> = {}): Card {
  return {
    plan_id: "p3", run_id: "r3", title: "Here’s the fix", summary: "Ravi takes Arun’s pickup",
    mine: null, others: [], steps: [], checked: true, fairness: null,
    approvals: [approval("priya", "Priya"), approval("mira", "Mira", "decline", "My knee is playing up.")],
    my_decision: null, can_approve: false, decide_for: [], ready_to_apply: false, applied: false, state: "declined",
    superseded: false, superseded_by: null, cancelled: false, cancelled_by_name: null, can_cancel: false,
    closed: false, expired: false, closes_at: null, closes_text: null, status_text: null,
    next_plan_id: null, retrying: true, gave_up: false,
    ...overrides,
  };
}
const common = { run_id: "r1", plan_id: "p1", reporter_id: "kofi", reporter_name: "Kofi", title: "You take Arun’s pickup", summary: "Priya takes Arun’s pickup at 17:30", mine: "Take Arun’s pickup at 17:30" };
function request(overrides: Partial<Extract<InboxItem, { kind: "approval_requested" }>> = {}): InboxItem {
  return { ...common, kind: "approval_requested", created_at: "2026-12-15T15:00:00Z", closes_at: "2026-12-15T16:00:00-08:00", closes_text: "16:00", ...overrides };
}
function applied(overrides: Partial<Extract<InboxItem, { kind: "plan_applied" }>> = {}): InboxItem {
  return { ...common, plan_id: "p2", kind: "plan_applied", title: "Arun’s pickup is covered", summary: "Ravi takes Arun’s pickup at 17:30", mine: null, applied_at: "2026-12-14T17:00:00-08:00", taker_id: "ravi", taker_name: "Ravi", ...overrides };
}
function declined(overrides: Partial<Extract<InboxItem, { kind: "plan_declined" }>> = {}): InboxItem {
  return { ...common, plan_id: "p3", kind: "plan_declined", title: "Here’s the fix", person_id: "mira", declined_at: "2026-12-14T09:00:00-08:00", ...overrides };
}
const people = [{ person_id: "priya", name: "Priya" }, { person_id: "kofi", name: "Kofi" }, { person_id: "ravi", name: "Ravi" }, { person_id: "mira", name: "Mira" }];
// 18:00 on 15 Dec in the household's -08:00 zone is already 16 Dec in UTC.
const NOW = new Date("2026-12-16T02:00:00Z");
const input = (inbox: InboxItem[], extra: Partial<ForYouInput> = {}): ForYouInput => ({ inbox, cards: { p3: cardOf() }, people, viewerId: "priya", now: NOW, ...extra });
const noSeedNames = (value: unknown) => { const text = JSON.stringify(value); for (const name of SEED_NAMES) expect(text).not.toContain(name); };

describe("buildForYou", () => {
  it("an empty inbox gives empty lists and count 0", () => {
    expect(buildForYou(input([]))).toEqual({ needs: [], earlier: [], count: 0 });
  });

  it("a request becomes a Needs you note from the item fields", () => {
    const item = request();
    const { needs } = buildForYou(input([item]));
    expect(needs).toHaveLength(1);
    expect(needs[0].title).toBe(`${item.reporter_name} could use a hand`);
    expect(needs[0].body).toBe(`Can you take Arun’s pickup at 17:30?`);
    expect(needs[0].when).toEqual({ by: true, text: "16:00" });
    expect(needs[0].who).toBe("Kofi");
    expect(needs[0].thanks).toBeNull();
    noSeedNames(needs);
  });

  it("the close time is the server's words, not worked out from closes_at", () => {
    const { needs } = buildForYou(input([request({ closes_at: "2026-12-16T21:15:00+05:30", closes_text: "9 Jan 09:00" })]));
    expect(needs[0].when).toEqual({ by: true, text: "9 Jan 09:00" });
    expect(buildForYou(input([request({ closes_text: null })])).needs[0].when).toBeNull();
  });

  it("needs are ordered by earliest close time, ties keep inbox order, no close time last", () => {
    const late = request({ plan_id: "late", closes_at: "2026-12-15T17:00:00-08:00", closes_text: "17:00" });
    const early = request({ plan_id: "early", closes_at: "2026-12-15T15:00:00-08:00", closes_text: "15:00" });
    const tieA = request({ plan_id: "tieA", closes_at: "2026-12-15T16:00:00-08:00", closes_text: "16:00" });
    const tieB = request({ plan_id: "tieB", closes_at: "2026-12-15T16:00:00-08:00", closes_text: "16:00" });
    const none = request({ plan_id: "none", closes_at: null, closes_text: null });
    const { needs } = buildForYou(input([none, late, tieA, early, tieB]));
    expect(needs.map((note) => note.plan_id)).toEqual(["early", "tieA", "tieB", "late", "none"]);
    expect(needs[4].when).toBeNull();
  });

  it("a request with no mine falls back to the summary with a full stop", () => {
    const item = request({ mine: null });
    expect(buildForYou(input([item])).needs[0].body).toBe(`${item.summary}.`);
  });

  it("a request from the viewer, or with no reporter, uses the backend title", () => {
    const own = request({ reporter_id: "priya", reporter_name: "Priya" });
    const legacy = request({ plan_id: "legacy", reporter_id: null, reporter_name: null });
    const { needs } = buildForYou(input([own, legacy]));
    expect(needs.map((note) => note.title)).toEqual([own.title, legacy.title]);
    expect(needs[1].who).toBeNull();
  });

  it("a declined item names the decliner, quotes the reason and picks one tail", () => {
    const note = (card: Card, item = declined()) => buildForYou(input([item], { cards: { p3: card } })).earlier[0];
    const retrying = note(cardOf());
    expect(retrying.title).toBe("Mira can’t this time");
    expect(retrying.body).toBe("“My knee is playing up.” We’re finding another way.");
    expect(retrying.when).toEqual({ by: false, text: "Yesterday" });
    expect(note(cardOf({ retrying: false, gave_up: true })).body).toBe("“My knee is playing up.” Nothing else fits yet. Talk it through together in the thread.");
    expect(note(cardOf({ retrying: false, next_plan_id: "p4" })).body).toBe("“My knee is playing up.” There’s another way.");
    expect(note(cardOf({ approvals: [approval("mira", "Mira", "decline")] })).body).toBe("We’re finding another way.");
    expect(note(cardOf(), declined({ person_id: "priya" })).title).toBe("You can’t this time");
    const stranger = declined({ person_id: "zed" });
    expect(note(cardOf(), stranger).title).toBe(stranger.title);
    expect(note(cardOf(), declined({ declined_at: null })).when).toBeNull();
  });

  it("a finished retry with nothing to show claims no search: the reason alone, or the summary", () => {
    const done = { retrying: false, gave_up: false, next_plan_id: null };
    const body = (card: Card) => buildForYou(input([declined()], { cards: { p3: card } })).earlier[0].body;
    expect(body(cardOf(done))).toBe("“My knee is playing up.”");
    expect(body(cardOf({ ...done, approvals: [approval("mira", "Mira", "decline")] }))).toBe("Priya takes Arun’s pickup at 17:30.");
  });

  it("several of the viewer's changes are listed, then asked about; one change stays a question", () => {
    const body = (mine: string) => buildForYou(input([request({ mine })])).needs[0].body;
    expect(body("Take Pickup at 17:30. Skip Gym")).toBe("Could you help? Take Pickup at 17:30. Skip Gym.");
    expect(body("Skip Gym")).toBe("Can you skip Gym?");
  });

  it("an empty summary renders no summary sentence", () => {
    expect(buildForYou(input([request({ mine: null, summary: "" })])).needs[0].body).toBe("");
    expect(buildForYou(input([applied({ summary: "" })])).earlier[0].body).toBe("Calendars are updated.");
    const card = cardOf({ retrying: false, approvals: [approval("mira", "Mira", "decline")] });
    expect(buildForYou(input([declined({ summary: "" })], { cards: { p3: card } })).earlier[0].body).toBe("");
  });

  it("a declined item is dropped while its card is missing", () => {
    const { earlier } = buildForYou(input([declined()], { cards: {} }));
    expect(earlier).toEqual([]);
  });

  it("an applied item uses title, summary and taker, and offers thanks only to someone else", () => {
    const item = applied();
    const note = buildForYou(input([item])).earlier[0];
    expect(note.covered).toBe(true);
    expect(note.who).toBe("Ravi");
    expect(note.title).toBe(item.title);
    expect(note.body).toBe(`${item.summary}. Calendars are updated.`);
    expect(note.thanks).toBe("Thank you so much, Ravi");
    expect(note.when).toEqual({ by: false, text: "Yesterday" });
    expect(buildForYou(input([applied()], { viewerId: "ravi" })).earlier[0].thanks).toBeNull();
    const noTaker = buildForYou(input([applied({ taker_id: null, taker_name: null })])).earlier[0];
    expect(noTaker.thanks).toBeNull();
    expect(noTaker.who).toBe("Kofi");
    expect(buildForYou(input([applied({ taker_name: "Ravi Kumar" })])).earlier[0].thanks).toBe("Thank you so much, Ravi");
  });

  it("count equals needs length, Earlier keeps inbox order and no item is in both lists", () => {
    const result = buildForYou(input([applied(), request(), declined(), request({ plan_id: "p9" }), request()]));
    expect(result.count).toBe(result.needs.length);
    expect(result.needs.map((note) => note.plan_id)).toEqual(["p1", "p9"]);
    expect(result.earlier.map((note) => note.plan_id)).toEqual(["p2", "p3"]);
    const keys = [...result.needs, ...result.earlier].map((note) => note.key);
    expect(new Set(keys).size).toBe(keys.length);
  });

  it("the same input gives the same output", () => {
    const value = input([request(), applied(), declined()]);
    expect(buildForYou(value)).toEqual(buildForYou(value));
  });
});

describe("dayLabel", () => {
  it("compares dates at the string's own offset, never the machine's", () => {
    // At NOW it is 15 Dec 18:00 in -08:00, 16 Dec 07:30 in +05:30 and 16 Dec 02:00 in UTC.
    expect(dayLabel("2026-12-15T09:00:00-08:00", NOW)).toBe("Today");
    expect(dayLabel("2026-12-16T01:00:00+05:30", NOW)).toBe("Today");
    expect(dayLabel("2026-12-15T23:00:00Z", NOW)).toBe("Yesterday");
    expect(dayLabel("2026-12-14T09:00:00-08:00", NOW)).toBe("Yesterday");
  });

  it("gives a weekday within the week, a date beyond it, and nothing for a bad string", () => {
    expect(dayLabel("2026-12-12T09:00:00-08:00", NOW)).toBe("Sat");
    expect(dayLabel("2026-12-01T09:00:00-08:00", NOW)).toBe("1 Dec");
    expect(dayLabel("yesterday", NOW)).toBe("");
    expect(dayLabel("2026-12-15", NOW)).toBe("");
  });
});

describe("a cancelled plan in the inbox", () => {
  const cancelled = (person_id: string | null, plan_id = "p4") => ({ ...common, plan_id, kind: "plan_cancelled", person_id, event: "Arun’s pickup", cancelled_at: "2026-12-15T09:00:00-08:00" }) as unknown as InboxItem;

  it("says who cancelled it, needs no card, and never reads as a decline", () => {
    const { earlier, count } = buildForYou(input([cancelled("kofi", "a"), cancelled("priya", "b"), cancelled(null, "c")], { cards: {} }));
    expect(earlier.map((note) => note.title)).toEqual(["Kofi cancelled this plan", "You cancelled this plan", "This plan was cancelled"]);
    expect(earlier[0].body).toBe("Arun’s pickup still needs someone.");
    expect(buildForYou(input([{ ...cancelled("kofi"), event: null } as InboxItem], { cards: {} })).earlier[0].body).toBe("");
    expect(earlier[0].when).toEqual({ by: false, text: "Today" });
    expect(count).toBe(0);
  });

  it("skips a kind the app does not know", () => {
    const unknown = { ...common, plan_id: "p3", kind: "plan_archived", person_id: "mira" } as unknown as InboxItem;
    expect(buildForYou(input([unknown])).earlier).toEqual([]);
  });
});
