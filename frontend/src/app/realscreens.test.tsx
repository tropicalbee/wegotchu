import { cleanup, fireEvent, render, renderHook, screen, waitFor, within } from "@testing-library/react";
import { readFileSync } from "node:fs";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { AddPlans } from "./AddPlans";
import { ALERT_LINES } from "./push";
import { AlertsRow } from "./AlertsRow";
import { Calendar } from "./Calendar";
import { familyTimeLine } from "./familyTime";
import { Household } from "./Household";
import { HouseholdDesktop } from "./HouseholdDesktop";
import { Invites } from "./Invites";
import { box, overlaps, placeLabels } from "./labels";
import { MyCalendar } from "./MyCalendar";
import { PlanNotes } from "./PlanNotes";
import { PlanCard } from "./PlanCard";
import { buildForYou } from "./forYou";
import { planVerdict, type PlanRow } from "./runModel";
import { cardFace } from "./planFace";
import { reach, reachLine } from "./reach";
import { useThread } from "./useThread";
import { ThreadLog } from "./Thread";
import { ApiError, createApi, type Api } from "./api";
import { initialThreadState, type Card } from "./threadModel";

beforeEach(() => { window.sessionStorage.clear(); window.localStorage.clear(); window.history.replaceState(null, "", "/"); });
afterEach(() => { cleanup(); vi.restoreAllMocks(); vi.unstubAllGlobals(); });

const person = (id: string, name: string, extra: object = {}) => ({ id, name, role: "kin", has_agent: true, is_dependent: false, can_drive: true, joined: false, signed_in: false, admin: false, you: false, invite: "none", ...extra });

function client(routes: Record<string, unknown>) {
  const read = async (path: string) => {
    if (!(path in routes)) throw new Error(`Unexpected route ${path}`);
    return structuredClone(routes[path]);
  };
  const api = {
    get: vi.fn(read), post: vi.fn(async (..._: unknown[]) => ({})), put: vi.fn(async (..._: unknown[]) => ({})), patch: vi.fn(async (..._: unknown[]) => ({})),
    remove: vi.fn(async (..._: unknown[]) => undefined), upload: vi.fn(),
    token: () => "t", session: () => ({ token: true, person_id: "priya", admin: true }), stream: () => new Promise(() => {}),
  };
  return api as unknown as Api & typeof api;
}

const family = () => ({
  "/household/admin": { household_name: "The Mensahs", timezone: "Europe/London", places_count: 0, places_without_travel: [], people: [person("priya", "Priya", { you: true, admin: true, joined: true, signed_in: true }), person("mira", "Mira"), person("arun", "Arun", { has_agent: false, is_dependent: true, joined: null, signed_in: null })] },
  "/household/usage": { used: 1, limit: 400, resets_at: "2026-12-16T00:00:00Z" },
  "/me": { person_id: "priya", name: "Priya", admin: true }, "/household/graph": { nodes: [] }, "/me/inbox": { items: [] },
});

describe.each([["phone", Household], ["laptop", HouseholdDesktop]])("managing a person on a %s", (_form, Screen) => {
  const open = async (name: string) => {
    fireEvent.click(await screen.findByRole("button", { name: new RegExp(`^.?${name}`) }));
    return within(await screen.findByRole("dialog"));
  };

  it("an adult can be made a manager; a child gets no switch", async () => {
    const api = client(family());
    render(<Screen client={api} />);
    const panel = await open("Mira");
    const manage = panel.getByRole("switch", { name: "Can manage the family" });
    expect(manage.getAttribute("aria-checked")).toBe("false");
    fireEvent.click(manage);
    await waitFor(() => expect(api.patch).toHaveBeenCalledWith("/household/people/mira", { admin: true }));
    cleanup();
    render(<Screen client={client(family())} />);
    expect((await open("Arun")).queryByRole("switch")).toBeNull();
  });

  it("removing asks first, shows the server's sentence, then removes", async () => {
    const api = client(family());
    api.remove.mockRejectedValueOnce(new ApiError(409, "Wait until the fix is done."));
    render(<Screen client={api} />);
    fireEvent.click((await open("Mira")).getByRole("button", { name: "Remove from the family" }));
    const ask = within(await screen.findByRole("dialog", { name: "Remove Mira?" }));
    expect(ask.getByText(/private notes can never be read again/)).toBeTruthy();
    expect(ask.getByRole("button", { name: "Keep Mira" })).toBeTruthy();
    expect(api.remove).not.toHaveBeenCalled();
    fireEvent.click(ask.getByRole("button", { name: "Remove" }));
    expect(await ask.findByText("Wait until the fix is done.")).toBeTruthy();
    fireEvent.click(ask.getByRole("button", { name: "Remove" }));
    await waitFor(() => expect(screen.queryByRole("dialog", { name: "Remove Mira?" })).toBeNull());
    expect(api.remove).toHaveBeenCalledWith("/household/people/mira");
  });
});

describe("how far a link reaches", () => {
  it.each([
    ["localhost", "computer"], ["127.0.0.1", "computer"], ["[::1]", "computer"],
    ["192.168.1.20", "home"], ["10.0.0.4", "home"], ["172.16.0.1", "home"], ["172.31.9.9", "home"], ["[fd12:3456::1]", "home"], ["[fe80::1]", "home"], ["nas.local", "home"], ["homeserver", "home"],
    ["172.32.0.1", "anywhere"], ["8.8.8.8", "anywhere"], ["family.example.com", "anywhere"], ["[2001:db8::1]", "anywhere"], ["10.example.com", "anywhere"],
  ])("%s is %s", (host, expected) => { expect(reach(host)).toBe(expected); });

  it("says so under an invite link made at home, and nothing from outside", async () => {
    expect(reachLine("family.example.com")).toBeNull();
    render(<Invites client={client({ "/household/checklist": { people: [], places_without_travel: [] }, "/me": { person_id: "priya" } })} />);
    expect(screen.getByText("This link works only on this computer.")).toBeTruthy();
  });
});

describe("the family's time", () => {
  const now = new Date("2026-12-15T12:00:00Z");
  it("names the city only when the clocks differ", () => {
    expect(familyTimeLine("Asia/Kolkata", now, 330)).toBeNull();
    expect(familyTimeLine("America/Argentina/Buenos_Aires", now, 330)).toBe("Times are in your family's time (Buenos Aires).");
    expect(familyTimeLine("Not/AZone", now, 0)).toBeNull();
    expect(familyTimeLine(null, now, 0)).toBeNull();
  });
});

const plans = (extra: object = {}) => ({
  "/me": { person_id: "priya", name: "Priya", admin: false, timezone: "Pacific/Chatham" }, "/household/checklist": { people: [], places_without_travel: [] },
  "/household/places": { places: [], travel: [] }, "/me/commitments": { commitments: [] }, "/ledger": { day: "2026-12-31", people: [] },
  "/me/calendar-link": { connected: false, host: null, last_synced_at: null, last_error: null }, "/household/graph": { nodes: [] }, "/me/inbox": { items: [] }, ...extra,
});
const type = (label: string, value: string) => fireEvent.change(screen.getByLabelText(label), { target: { value } });

describe("plans", () => {
  it("an end before the start is sent as the next day, and says so", async () => {
    const api = client(plans());
    api.post.mockResolvedValue({ commitments: [] });
    render(<AddPlans client={api} />);
    expect(await screen.findByText("Times are in your family's time (Chatham).")).toBeTruthy();
    type("What", "Night shift"); type("From", "23:00"); type("To", "01:00");
    expect(screen.getByText("Ends the next day")).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: "Add plan" }));
    await waitFor(() => expect(api.post).toHaveBeenCalledWith("/me/commitments", expect.objectContaining({ start: "2026-12-31T23:00", end: "2027-01-01T01:00" })));
  });

  it("the edit form does the same, and Your calendar names the family's time", async () => {
    const api = client(plans({ "/me/commitments": { commitments: [{ id: "a", title: "Night shift", start: "2026-12-31T22:00:00+05:30", end: "2026-12-31T23:00:00+05:30", source: "manual" }] } }));
    render(<MyCalendar client={api} />);
    expect(await screen.findByText("Times are in your family's time (Chatham).")).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: /Night shift/ }));
    type("To", "01:00");
    expect(screen.getByText("Ends the next day")).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: "Save" }));
    await waitFor(() => expect(api.put).toHaveBeenCalledWith("/me/commitments/a", expect.objectContaining({ start: "2026-12-31T22:00:00", end: "2027-01-01T01:00:00" })));
  });

  it.each([[1, "Added 2 plans. 1 all-day event was left out."], [3, "Added 2 plans. 3 all-day events were left out."], [0, "Added 2 plans"]])("after an import with %i all-day events", async (all_day, text) => {
    const api = client(plans());
    api.put.mockResolvedValue({ imported: 2, updated: 0, removed: 0, unknown_locations: [], all_day });
    render(<Calendar client={api} />);
    type("Paste your calendar link", "https://example.org/a.ics");
    const connect = screen.getByRole("button", { name: "Connect calendar" }) as HTMLButtonElement;
    await waitFor(() => expect(connect.disabled).toBe(false));
    fireEvent.click(connect);
    expect((await screen.findByRole("status")).textContent).toBe(text);
  });
});

describe("the day of a new plan", () => {
  // The household is on 31 December 2026 whatever this device's date says.
  const send = async (choose: string[], from = "09:00", to = "10:00") => {
    const api = client(plans());
    api.post.mockResolvedValue({ commitments: [] });
    render(<AddPlans client={api} />);
    await screen.findByRole("button", { name: "Today" });
    for (const name of choose) fireEvent.click(screen.getByRole("button", { name }));
    type("What", "Dentist"); type("From", from); type("To", to);
    fireEvent.click(screen.getByRole("button", { name: "Add plan" }));
    await waitFor(() => expect(api.post).toHaveBeenCalled());
    return api.post.mock.calls[0][1];
  };

  it("offers the household's seven days with today chosen", async () => {
    render(<AddPlans client={client(plans())} />);
    const today = await screen.findByRole("button", { name: "Today" });
    expect(today.getAttribute("aria-pressed")).toBe("true");
    for (const name of ["Fri 1", "Sat 2", "Sun 3", "Mon 4", "Tue 5", "Wed 6"]) expect(screen.getByRole("button", { name })).toBeTruthy();
    expect(screen.queryByRole("button", { name: "Thu 7" })).toBeNull();
  });

  it.each([
    ["another day", ["Sat 2"], "09:00", "10:00", "2027-01-02T09:00", "2027-01-02T10:00", "none"],
    ["overnight on another day", ["Sat 2"], "23:00", "01:00", "2027-01-02T23:00", "2027-01-03T01:00", "none"],
    ["weekly on another day", ["Every week", "Mon 4"], "09:00", "10:00", "2027-01-04T09:00", "2027-01-04T10:00", "weekly"],
    ["weekdays after a day was picked", ["Sat 2", "Weekdays"], "09:00", "10:00", "2026-12-31T09:00", "2026-12-31T10:00", "weekdays"],
  ])("sends %s", async (_name, choose, from, to, start, end, repeat) => {
    expect(await send(choose, from, to)).toMatchObject({ start, end, repeat });
    if (repeat === "weekdays") expect(screen.queryByRole("button", { name: "Today" })).toBeNull();
  });
});

describe("a plan that ended", () => {
  const card = { plan_id: "p", title: "Here’s the fix", mine: null, others: [], approvals: [], decide_for: [], my_decision: null, can_approve: false, outdated: true, superseded: false, cancelled: false } as unknown as Card;
  it("is headed This plan is off only for someone with no part in it", () => {
    expect(cardFace(card, "priya").title).toBe("This plan is off");
    expect(cardFace({ ...card, outdated: false, cancelled: true }, "priya").title).toBe("This plan is off");
    expect(cardFace({ ...card, mine: "Take the pickup" }, "priya").title).toBe("Here’s the fix");
    expect(cardFace({ ...card, outdated: false, applied: true }, "priya").title).toBe("Here’s the fix");
  });
});

/** A browser that can take push alerts, with nothing granted yet. */
function browser(permission: NotificationPermission = "default", answer: NotificationPermission = "granted") {
  const notification = { permission, requestPermission: vi.fn(async () => { notification.permission = answer; return answer; }) };
  let held: object | null = null;
  const made = { endpoint: "https://fcm.googleapis.com/x", unsubscribe: vi.fn(async () => { held = null; return true; }), toJSON: () => ({ endpoint: "https://fcm.googleapis.com/x", keys: { p256dh: "a", auth: "b" } }) };
  const worker = { pushManager: { getSubscription: async () => held, subscribe: vi.fn(async () => (held = made)) } };
  vi.stubGlobal("Notification", notification);
  vi.stubGlobal("PushManager", class {});
  vi.stubGlobal("isSecureContext", true);
  Object.defineProperty(navigator, "serviceWorker", { configurable: true, value: { register: vi.fn(async () => worker), ready: Promise.resolve(worker), getRegistration: async () => worker } });
  return { notification, worker };
}

describe("alerts", () => {
  const row = () => screen.getByRole("switch", { name: "Alerts when wegotchu is closed" }) as HTMLButtonElement;

  it("asks only after the tap, saves the address, and can be turned off with it", async () => {
    const { notification } = browser();
    const api = client({ "/me/push": { public_key: "AQAB", devices: [] } });
    render(<AlertsRow client={api} />);
    await waitFor(() => expect(row().disabled).toBe(false));
    expect(screen.getByText(ALERT_LINES.off)).toBeTruthy();
    expect(notification.requestPermission).not.toHaveBeenCalled();
    fireEvent.click(row());
    expect(await screen.findByText("On for this device.")).toBeTruthy();
    expect(api.put).toHaveBeenCalledWith("/me/push", { endpoint: "https://fcm.googleapis.com/x", keys: { p256dh: "a", auth: "b" } });
    fireEvent.click(row());
    expect(await screen.findByText(ALERT_LINES.off)).toBeTruthy();
    expect(api.remove).toHaveBeenCalledWith("/me/push", { endpoint: "https://fcm.googleapis.com/x" });
  });

  it.each([
    ["blocked", () => { browser("denied"); }, "Your browser blocks alerts for this page. Allow them in its settings."],
    ["no secure address", () => { browser(); vi.stubGlobal("isSecureContext", false); }, "Alerts need the secure address of wegotchu. Ask the person who set it up."],
    ["an iPhone in the browser", () => { browser(); vi.spyOn(navigator, "userAgent", "get").mockReturnValue("iPhone"); }, "On an iPhone, first add wegotchu to your home screen: Share, then Add to Home Screen."],
  ])("says why it cannot be turned on: %s", (_name, arrange, line) => {
    arrange();
    render(<AlertsRow client={client({})} />);
    expect(screen.getByText(line)).toBeTruthy();
    expect(row().disabled).toBe(true);
  });

  it("the offer under a card turns them on, and only on a tap", async () => {
    const { notification } = browser();
    render(<PlanNotes client={client({ "/me/push": { public_key: "AQAB" } })} nudge />);
    expect(notification.requestPermission).not.toHaveBeenCalled();
    fireEvent.click(screen.getByRole("button", { name: "Turn on alerts" }));
    expect(await screen.findByText("On for this device.")).toBeTruthy();
  });

  it("DELETE carries the address in its body", async () => {
    const fetch = vi.fn(async (..._: unknown[]) => new Response(null, { status: 204 }));
    await createApi({ baseUrl: "http://x", storage: null, fetch: fetch as never }).remove("/me/push", { endpoint: "e" });
    expect(fetch.mock.calls[0][1]).toMatchObject({ method: "DELETE", body: '{"endpoint":"e"}' });
  });

  const thread = () => client({ "/thread": { items: [], next_before: null }, "/me": { person_id: "priya", name: "Priya" }, "/ledger": { people: [] } });

  it("offers once, after the first Approve, and reports a reason left out", async () => {
    browser();
    const api = thread();
    const { result } = renderHook(() => useThread(api));
    await waitFor(() => expect(result.current.member).toBeTruthy());
    await result.current.approve("p1");
    await waitFor(() => expect(result.current.nudge).toBe("p1"));
    await result.current.approve("p2");
    expect(result.current.nudge).toBe("p1");
    api.post.mockResolvedValue({ reason_left_out: true });
    await result.current.decline("p3", { reason: "my knee" });
    await waitFor(() => expect(result.current.leftOut).toBe("p3"));
    render(<PlanNotes client={api} leftOut />);
    expect(screen.getByText("Your reason repeats a private note, so we left it out.")).toBeTruthy();
  });

  it("the worker caches nothing and stays quiet while a window is in front", async () => {
    const source = readFileSync("public/sw.js", "utf8");
    expect(source).not.toMatch(/addEventListener\("fetch"|caches\./);
    const handlers: Record<string, (event: unknown) => void> = {};
    const shown = vi.fn();
    let focused = true;
    const self = { addEventListener: (name: string, run: (event: unknown) => void) => { handlers[name] = run; }, clients: { matchAll: async () => [{ focused }] }, registration: { showNotification: shown } };
    new Function("self", source)(self);
    const push = async () => { let done: unknown; handlers.push({ data: { text: () => "A plan is settled" }, waitUntil: (work: unknown) => { done = work; } }); await done; };
    await push();
    expect(shown).not.toHaveBeenCalled();
    focused = false;
    await push();
    expect(shown).toHaveBeenCalledWith("wegotchu", expect.objectContaining({ body: "A plan is settled" }));
  });
});

describe("a last resort", () => {
  const card = {
    plan_id: "p", title: "You take the pickup", summary: "Emma takes the pickup", mine: "Take the pickup at 17:00", others: [], steps: [], checked: true, fairness: null,
    approvals: [{ person_id: "emma", name: "Emma", decision: null }], decide_for: [], my_decision: null, can_approve: true, can_cancel: false, closes_text: null, last_resort: true, last_resort_person: { person_id: "emma", name: "Emma" },
  } as unknown as Card;
  const asked = "You’ve helped a lot lately, and we tried everyone else first. Could you, just this once? It’s okay to say no.";

  it("asks the helper kindly, and tells everyone else why", () => {
    expect(cardFace(card, "emma").note).toBe(asked);
    expect(cardFace(card, "priya").note).toBe("Emma has helped a lot lately, but nobody else can today.");
    expect(cardFace({ ...card, applied: true }, "emma").note).toBeNull();
    expect(cardFace({ ...card, last_resort: false }, "emma").note).toBeNull();
  });

  it("shows the words on the card and asks for no reason to decline", () => {
    render(<PlanCard card={card} viewerId="emma" approve={vi.fn()} decline={vi.fn()} apply={vi.fn()} cancel={vi.fn()} download={vi.fn()} />);
    expect(screen.getByText(asked)).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: "Decline" }));
    expect(screen.getByLabelText("No reason needed.")).toBeTruthy();
  });

  it("starts the helper's For you note with what was tried, and nobody else's", () => {
    const body = (viewerId: string) => buildForYou({ inbox: [{ kind: "approval_requested", run_id: "r", plan_id: "p", reporter_id: null, reporter_name: null, title: "t", summary: "s", mine: "Take the pickup at 17:00", created_at: "", last_resort: true, last_resort_person: { person_id: "emma", name: "Emma" } }], cards: {}, people: [], viewerId, now: new Date() }).needs[0].body;
    expect(body("emma")).toBe("We tried everyone else first. Can you take the pickup at 17:00?");
    expect(body("priya")).toBe("Can you take the pickup at 17:00?");
  });

  it("is labelled in the plan list", () => {
    const plan = { plan_id: "p", valid: true, applied: false, rejected_for: null, violations: [], last_resort: true } as unknown as PlanRow;
    expect(planVerdict(plan, plan, []).text).toBe("Last resort");
    expect(planVerdict({ ...plan, last_resort: false }, plan, []).text).toBe("Chosen");
  });
});

describe("choice chips", () => {
  it("show the day after the title when it is not today", () => {
    const state = { ...initialThreadState, status: "ready" as const, local: [{ id: "a", kind: "answer" as const, text: "Which plan?", ts: "2026-12-15T12:00:00Z", choices: [{ id: "c", title: "Sophie school pickup", when: "Fri 17:30" }, { id: "d", title: "Swim", when: null }] }] };
    render(<ThreadLog thread={{ state, member: null, pending: {}, failed: {}, waiting: null, client: client({}) } as never} />);
    expect(screen.getByRole("button", { name: "Sophie school pickup, Fri 17:30" })).toBeTruthy();
    expect(screen.getByRole("button", { name: "Swim" })).toBeTruthy();
  });
});

describe("graph labels", () => {
  it("stay inside, clear of each other and of the circles, or are left out", () => {
    const circle = box(100, 100, 40, 40);
    const line = { from: [100, 20] as const, to: [100, 100] as const, text: "Pickup 17:30" };
    const cross = { from: [20, 60] as const, to: [180, 60] as const, text: "Swim 18:00" };
    const spots = placeLabels([line, cross], [circle], 200, 200, 10);
    const corners = spots.map((spot, i) => box(spot!.x, spot!.y, [line, cross][i].text.length * 6 + 4, 12, spot!.angle));
    expect(overlaps(corners[0], corners[1])).toBe(false);
    for (const shape of corners) {
      expect(overlaps(shape, circle)).toBe(false);
      for (const [x, y] of shape) expect(x >= 0 && x <= 200 && y >= 0 && y <= 200).toBe(true);
    }
    expect(placeLabels([{ ...line, text: "A title far too long to fit on this little canvas at all" }], [], 200, 200, 10)).toEqual([null]);
  });
});
