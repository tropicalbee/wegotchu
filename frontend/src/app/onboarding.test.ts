import { beforeEach, describe, expect, it, vi } from "vitest";
import api from "./api";
import { nextStep, seen, type Checklist } from "./onboarding";

const member = { token: true, person_id: "priya", admin: false };
const admin = { ...member, admin: true };
const household = { state: "ready" };
function checklist(): Checklist {
  return {
    places_count: 2, places_without_travel: [],
    people: [
      { person_id: "priya", name: "Priya", has_agent: true, is_dependent: false, joined: true, has_calendar: false, builder_confirmed: false },
      { person_id: "nikhil", name: "Nikhil", has_agent: true, is_dependent: false, joined: false, has_calendar: false, builder_confirmed: false },
    ],
  };
}

describe("next onboarding step", () => {
  it("takes visitors to setup only for an empty household, otherwise join", () => {
    const visitor = { token: false, person_id: null, admin: false };
    expect(nextStep(visitor, { state: "empty" }, checklist())).toBe("/app/setup");
    expect(nextStep(visitor, household, checklist())).toBe("/app/join");
  });

  it("orders admin people/places/travel/invites before their own calendar", () => {
    const data = checklist();
    data.places_count = 0;
    expect(nextStep(admin, household, data)).toBe("/app/start");
    data.places_count = 2; data.places_without_travel = [{ id: "studio", name: "Studio" }];
    expect(nextStep(admin, household, data)).toBe("/app/places");
    data.places_without_travel = [];
    expect(nextStep(admin, household, data)).toBe("/app/invites");
    expect(nextStep({ ...admin, invites_visited: true }, household, data)).toBe("/app/calendar");
  });

  it("asks an admin with no other household person to return to family setup", () => {
    const data = checklist(); data.people = [data.people[0]];
    expect(nextStep(admin, household, data)).toBe("/app/start");
  });

  it("takes members through calendar, understanding, notes, then the thread", () => {
    const data = checklist();
    expect(nextStep(member, household, data)).toBe("/app/calendar");
    data.people[0].has_calendar = true;
    expect(nextStep(member, household, data)).toBe("/app/understood");
    data.people[0].builder_confirmed = true;
    expect(nextStep(member, household, data)).toBe("/app/notes");
    expect(nextStep({ ...member, notes_seen: true }, household, data)).toBe("/app");
  });

  it("lets a member who skipped the calendar reach the thread after notes", () => {
    const data = checklist();
    expect(nextStep({ ...member, calendar_skipped: true }, household, data)).toBe("/app/notes");
    expect(nextStep({ ...member, calendar_skipped: true, notes_seen: true }, household, data)).toBe("/app");
  });
});

describe("seen flags", () => {
  const signIn = (person_id: string) => api.acceptSession({ token: "t", person_id, admin: false });
  beforeEach(() => { window.localStorage.clear(); window.sessionStorage.clear(); });

  it("a new tab remembers them, and another member on this device does not inherit them", async () => {
    signIn("priya");
    seen("notes_seen", true);
    // A new tab: empty sessionStorage and freshly loaded modules, the same localStorage.
    window.sessionStorage.clear();
    vi.resetModules();
    const next = (await import("./onboarding")).seen;
    expect(next("notes_seen")).toBe(true);
    expect(window.localStorage.getItem("wegotchu.notes_seen.priya")).toBe("true");
    (await import("./api")).default.acceptSession({ token: "t", person_id: "nikhil", admin: false });
    expect(next("notes_seen")).toBe(false);
  });

  it("with storage blocked the in-memory fallback is per member too", () => {
    signIn("priya");
    vi.spyOn(Storage.prototype, "setItem").mockImplementation(() => { throw new Error("blocked"); });
    vi.spyOn(Storage.prototype, "getItem").mockImplementation(() => { throw new Error("blocked"); });
    seen("calendar_skipped", true);
    expect(seen("calendar_skipped")).toBe(true);
    signIn("nikhil");
    expect(seen("calendar_skipped")).toBe(false);
  });
});
