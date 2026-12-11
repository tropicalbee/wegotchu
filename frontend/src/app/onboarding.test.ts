import { describe, expect, it } from "vitest";
import { nextStep, type Checklist } from "./onboarding";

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
