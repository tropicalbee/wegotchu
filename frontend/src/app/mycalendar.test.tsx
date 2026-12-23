import { cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { AddPlans } from "./AddPlans";
import { Calendar } from "./Calendar";
import { MyCalendar, MyCalendarDesktop } from "./MyCalendar";
import { Settings } from "./Settings";
import { SettingsDesktop } from "./SettingsDesktop";
import { ApiError, type Api } from "./api";
import { keepOrigin, returnTo } from "./navigation";
import { groupWeek } from "./useMyCalendar";
import type { OwnCommitment } from "./useCalendar";

const SEED = ["Sarah", "William", "Ellie", "Emma", "Sophie"];
const noSeed = () => { for (const name of SEED) expect(document.body.textContent ?? "").not.toContain(name); };

beforeEach(() => { window.sessionStorage.clear(); window.localStorage.clear(); window.history.replaceState(null, "", "/"); });
afterEach(() => { cleanup(); vi.restoreAllMocks(); window.history.replaceState(null, "", "/"); });

const DAY = "2026-12-16";
const at = (day: string, time: string) => `${day}T${time}:00+05:30`;
const row = (id: string, title: string, day: string, from: string, to: string, over: Partial<OwnCommitment> = {}): OwnCommitment =>
  ({ id, title, start: at(day, from), end: at(day, to), source: "ics", visibility: "shared", place_id: null, for_person_id: null, requires: null, ...over });
const PICKUP = "manual-aaa|2026-12-16";

function world(over: { connected?: boolean; lastError?: string | null } = {}) {
  return {
    link: { connected: over.connected ?? true, host: over.connected === false ? null : "calendar.example.org", last_synced_at: over.connected === false ? null : new Date(Date.now() - 12 * 60000).toISOString(), last_error: over.lastError ?? null },
    commitments: [
      row("ics-1|2026-12-16", "Clinic shift", DAY, "09:00", "12:30"),
      row(PICKUP, "Pick up Kofi", DAY, "15:15", "15:45", { source: "manual", place_id: "hillcrest", for_person_id: "kofi" }),
      row("manual-bbb|2026-12-16", "Physio", DAY, "18:00", "19:00", { source: "manual", visibility: "busy_only" }),
      row("ics-2|2026-12-17", "Swim club", "2026-12-17", "17:30", "18:15"),
      row("ics-3|2026-12-19", "Dentist", "2026-12-19", "10:00", "10:30"),
    ] as OwnCommitment[],
    travel: [{ id: "pool", name: "Riverside Pool" }, { id: "okafor", name: "Dr Okafor" }],
  };
}

type World = ReturnType<typeof world>;
function client(state: World = world(), hooks: { gate?: Promise<unknown>; syncFails?: boolean; syncGate?: Promise<unknown> } = {}) {
  const api = {
    token: () => "token", session: () => ({ token: true, person_id: "priya", admin: false }),
    get: vi.fn(async (path: string) => {
      if (hooks.gate && path === "/me/calendar-link") await hooks.gate;
      if (path === "/me") return { person_id: "priya", name: "Priya Nair", admin: false };
      if (path === "/me/calendar-link") return state.link;
      if (path === "/me/commitments") return { commitments: state.commitments };
      if (path === "/household/checklist") return { people: [], places_without_travel: state.travel };
      if (path === "/household/places") return { places: [{ id: "hillcrest", name: "Hillcrest School", owner_id: null }], travel: [] };
      if (path === "/ledger") return { day: DAY, people: [] };
      if (path === "/household/graph") return { nodes: [{ data: { id: "priya", name: "Priya Nair", type: "Person" } }, { data: { id: "kofi", name: "Kofi", type: "Person", is_dependent: true } }], edges: [] };
      if (path === "/me/notes") return { notes: [] };
      if (path === "/google/status") return { configured: false, connected: false };
      if (path === "/me/devices") return [];
      throw new Error(`Unexpected route ${path}`);
    }),
    post: vi.fn(async (path: string) => {
      if (path === "/me/calendar-link/sync") {
        if (hooks.syncGate) await hooks.syncGate;
        if (hooks.syncFails) throw new ApiError(502, "the link was not found");
      }
      return {};
    }),
    put: vi.fn(async (path: string, body: { title: string; start: string; end: string }) => {
      const id = decodeURIComponent(path.slice("/me/commitments/".length));
      state.commitments = state.commitments.map((c) => c.id === id ? { ...c, title: body.title, start: at(body.start.slice(0, 10), body.start.slice(11, 16)), end: at(body.end.slice(0, 10), body.end.slice(11, 16)) } : c);
      return {};
    }),
    remove: vi.fn(async (path: string) => {
      if (path === "/me/calendar-link") state.link = { connected: false, host: null, last_synced_at: null, last_error: null };
      else state.commitments = state.commitments.filter((c) => c.id !== decodeURIComponent(path.slice("/me/commitments/".length)));
      return undefined;
    }),
    join: vi.fn(), download: vi.fn(),
    stream: vi.fn(async () => undefined),
  };
  return api as unknown as Api & typeof api;
}

describe("groupWeek", () => {
  const plans = [row("a", "Clinic shift", DAY, "09:00", "10:00"), row("b", "Swim club", "2026-12-17", "17:30", "18:15"), row("c", "Dentist", "2026-12-19", "10:00", "10:30")];

  it("puts each plan on its local day, labels today, and keeps seven days", () => {
    const week = groupWeek(plans, DAY);
    expect(week[0]).toMatchObject({ key: DAY, label: "Today, Wed 16 Dec", today: true });
    expect(week[0].plans.map((p) => p.id)).toEqual(["a"]);
    expect(week[1]).toMatchObject({ key: "2026-12-17", label: "Thu 17 Dec" });
    expect(week[1].plans.map((p) => p.id)).toEqual(["b"]);
    expect(week.find((d) => d.key === "2026-12-19")?.plans.map((p) => p.id)).toEqual(["c"]);
  });

  it("shows one empty day as a single line and merges consecutive empty days", () => {
    const week = groupWeek(plans, DAY);
    expect(week.map((d) => d.label)).toEqual(["Today, Wed 16 Dec", "Thu 17 Dec", "Fri 18 Dec", "Sat 19 Dec", "Sun 20 to Tue 22 Dec"]);
    expect(week[2].plans).toEqual([]);
    expect(week[4].plans).toEqual([]);
  });

  it("uses the date in the start text, not the viewer's zone, and ignores days outside the week", () => {
    const late = row("late", "Late call", "2026-12-17", "23:30", "23:45");
    const outside = row("out", "Next week", "2026-12-23", "10:00", "11:00");
    const week = groupWeek([late, outside], DAY);
    expect(week.find((d) => d.key === "2026-12-17")?.plans.map((p) => p.id)).toEqual(["late"]);
    expect(week.flatMap((d) => d.plans).some((p) => p.id === "out")).toBe(false);
  });

  it("names both months when an empty run crosses a month end", () => {
    const week = groupWeek([], "2026-12-29");
    expect(week.map((d) => d.label)).toEqual(["Today, Tue 29 Dec", "Wed 30 Dec to Mon 4 Jan"]);
  });
});

describe("return origin", () => {
  it("reads settings and my-calendar, ignores anything else, and keeps the flag", () => {
    window.history.replaceState(null, "", "/app/plans?from=my-calendar");
    expect(returnTo()).toBe("/app/my-calendar");
    expect(keepOrigin("/app/calendar")).toBe("/app/calendar?from=my-calendar");
    window.history.replaceState(null, "", "/app/plans?from=settings");
    expect(returnTo()).toBe("/app/settings");
    expect(keepOrigin("/app/calendar")).toBe("/app/calendar?from=settings");
    window.history.replaceState(null, "", "/app/plans?from=elsewhere");
    expect(returnTo()).toBeNull();
    expect(keepOrigin("/app/calendar")).toBe("/app/calendar");
  });
});

describe("Your calendar page", () => {
  it("shows the week, link row and places notice, with only your own plans' real titles", async () => {
    render(<MyCalendar client={client()} />);
    await screen.findByText("Clinic shift");
    expect(screen.getByText("Today, Wed 16 Dec")).toBeTruthy();
    expect(screen.getByText("Sun 20 to Tue 22 Dec")).toBeTruthy();
    expect(screen.getByText(/calendar.example.org, synced 12 min ago/)).toBeTruthy();
    expect(screen.getByText("2 places with no travel time")).toBeTruthy();
    expect(screen.getByText(/Riverside Pool, Dr Okafor/)).toBeTruthy();
    expect(screen.getByText("16 to 22 Dec, 5 plans")).toBeTruthy();
    expect(screen.getByText("For Kofi, Hillcrest School")).toBeTruthy();
    noSeed();
  });

  it("makes only plans added by hand into buttons, and opens the edit sheet with the title", async () => {
    render(<MyCalendar client={client()} />);
    await screen.findByText("Clinic shift");
    expect(screen.queryByRole("button", { name: /Clinic shift/ })).toBeNull();
    expect(screen.queryByRole("button", { name: /Swim club/ })).toBeNull();
    fireEvent.click(screen.getByRole("button", { name: /Pick up Kofi/ }));
    const sheet = await screen.findByRole("dialog");
    expect((within(sheet).getByLabelText("What") as HTMLInputElement).value).toBe("Pick up Kofi");
    expect((within(sheet).getByLabelText("From") as HTMLInputElement).value).toBe("15:15");
    expect(within(sheet).getByRole("button", { name: /Wed 16/ }).getAttribute("aria-pressed")).toBe("true");
    noSeed();
  });

  it("saves the picked day and typed times as local ISO strings and shows the reloaded plan", async () => {
    const api = client();
    render(<MyCalendar client={api} />);
    fireEvent.click(await screen.findByRole("button", { name: /Pick up Kofi/ }));
    const sheet = await screen.findByRole("dialog");
    fireEvent.change(within(sheet).getByLabelText("What"), { target: { value: "Pick up Kofi early" } });
    fireEvent.click(within(sheet).getByRole("button", { name: /Fri 18/ }));
    fireEvent.change(within(sheet).getByLabelText("From"), { target: { value: "16:00" } });
    fireEvent.change(within(sheet).getByLabelText("To"), { target: { value: "16:45" } });
    expect(within(sheet).getByText(/Saving changes it for everyone/)).toBeTruthy();
    fireEvent.click(within(sheet).getByRole("button", { name: "Save" }));
    await waitFor(() => expect(api.put).toHaveBeenCalledTimes(1));
    expect(api.put).toHaveBeenCalledWith(`/me/commitments/${encodeURIComponent(PICKUP)}`, { title: "Pick up Kofi early", start: "2026-12-18T16:00:00", end: "2026-12-18T16:45:00", visibility: "shared" });
    await waitFor(() => expect(screen.queryByRole("dialog")).toBeNull());
    await screen.findByText("Fri 18 Dec");
    expect(screen.getByRole("button", { name: /Pick up Kofi early/ }).textContent).toContain("16:00");
    expect(screen.queryByText("Pick up Kofi")).toBeNull();
    noSeed();
  });

  it("keeps the edit sheet open and shows the error when saving fails", async () => {
    const api = client();
    api.put.mockRejectedValueOnce(new ApiError(409, "a run is already in progress"));
    render(<MyCalendar client={api} />);
    fireEvent.click(await screen.findByRole("button", { name: /Pick up Kofi/ }));
    const sheet = await screen.findByRole("dialog");
    fireEvent.click(within(sheet).getByRole("button", { name: "Save" }));
    expect(await within(sheet).findByText("wegotchu is working on a fix. Try again in a minute.")).toBeTruthy();
    expect(screen.getByRole("dialog")).toBeTruthy();
  });

  it("asks before removing a plan and sends DELETE only from the confirm button", async () => {
    const api = client();
    render(<MyCalendar client={api} />);
    fireEvent.click(await screen.findByRole("button", { name: /Pick up Kofi/ }));
    fireEvent.click(await screen.findByRole("button", { name: "Remove this plan" }));
    const confirm = await screen.findByRole("dialog");
    expect(within(confirm).getByText("It comes off your calendar and the family's. A fix still waiting on it will need to be worked out again.")).toBeTruthy();
    expect(api.remove).not.toHaveBeenCalled();
    fireEvent.click(within(confirm).getByRole("button", { name: "Keep it" }));
    await waitFor(() => expect(screen.queryByRole("dialog")).toBeNull());
    expect(api.remove).not.toHaveBeenCalled();
    fireEvent.click(screen.getByRole("button", { name: /Pick up Kofi/ }));
    fireEvent.click(await screen.findByRole("button", { name: "Remove this plan" }));
    fireEvent.click(await screen.findByRole("button", { name: "Remove plan" }));
    await waitFor(() => expect(api.remove).toHaveBeenCalledWith(`/me/commitments/${encodeURIComponent(PICKUP)}`));
    await waitFor(() => expect(screen.queryByText("Pick up Kofi")).toBeNull());
    expect(api.remove).toHaveBeenCalledTimes(1);
  });

  it("asks before disconnecting and reloads into the not-linked page", async () => {
    const api = client();
    render(<MyCalendar client={api} />);
    fireEvent.click(await screen.findByRole("button", { name: "Disconnect calendar link" }));
    const confirm = await screen.findByRole("dialog");
    expect(within(confirm).getByText("wegotchu stops checking the link. Plans it already brought in stay as they are.")).toBeTruthy();
    expect(api.remove).not.toHaveBeenCalled();
    fireEvent.click(within(confirm).getByRole("button", { name: "Keep it linked" }));
    await waitFor(() => expect(screen.queryByRole("dialog")).toBeNull());
    expect(api.remove).not.toHaveBeenCalled();
    fireEvent.click(screen.getByRole("button", { name: "Disconnect calendar link" }));
    fireEvent.click(await screen.findByRole("button", { name: "Disconnect" }));
    await waitFor(() => expect(api.remove).toHaveBeenCalledWith("/me/calendar-link"));
    expect(await screen.findByText(/Not linked/)).toBeTruthy();
    expect(screen.queryByRole("button", { name: "Disconnect calendar link" })).toBeNull();
  });

  it("shows a busy-only plan with its real title and says who sees what", async () => {
    render(<MyCalendar client={client()} />);
    const button = await screen.findByRole("button", { name: /Physio/ });
    expect(button.textContent).toContain("Only you see the title. Family sees Busy");
    expect(screen.queryByText("Busy", { exact: true })).toBeNull();
  });

  it("keeps a busy-only plan busy-only when it is saved", async () => {
    const api = client();
    render(<MyCalendar client={api} />);
    fireEvent.click(await screen.findByRole("button", { name: /Physio/ }));
    const sheet = await screen.findByRole("dialog");
    fireEvent.click(within(sheet).getByRole("button", { name: "Save" }));
    await waitFor(() => expect(api.put).toHaveBeenCalled());
    expect(api.put.mock.calls[0][1]).toMatchObject({ visibility: "busy_only" });
  });

  it("without a link says Not linked, offers Link, and has no disconnect section", async () => {
    const api = client(world({ connected: false }));
    render(<MyCalendar client={api} />);
    await screen.findByText(/Not linked/);
    expect(screen.queryByRole("button", { name: "Disconnect calendar link" })).toBeNull();
    expect(screen.queryByText("Stop reading this link")).toBeNull();
    fireEvent.click(screen.getByRole("button", { name: /Calendar link/ }));
    expect(location.pathname + location.search).toBe("/app/calendar?from=my-calendar");
  });

  it("shows a failed sync in the row and offers Try again; while syncing it reads Syncing and is disabled", async () => {
    let release: () => void = () => undefined;
    const api = client(world(), { syncFails: true, syncGate: new Promise<void>((resolve) => { release = resolve; }) });
    render(<MyCalendar client={api} />);
    await screen.findByText(/synced 12 min ago/);
    fireEvent.click(screen.getByRole("button", { name: /Sync now/ }));
    const busy = await screen.findByRole("button", { name: /Syncing\.\.\./ });
    expect((busy as HTMLButtonElement).disabled).toBe(true);
    release();
    expect(await screen.findByText(/Last sync failed: the link was not found/)).toBeTruthy();
    const again = screen.getByRole("button", { name: /Try again/ });
    expect((again as HTMLButtonElement).disabled).toBe(false);
    expect(api.post).toHaveBeenCalledWith("/me/calendar-link/sync", {});
  });

  it("syncs, then reloads the week", async () => {
    const state = world();
    const api = client(state);
    render(<MyCalendar client={api} />);
    await screen.findByText("Clinic shift");
    state.commitments = [...state.commitments, row("ics-9|2026-12-18", "Parents' evening", "2026-12-18", "19:00", "20:00")];
    fireEvent.click(screen.getByRole("button", { name: /Sync now/ }));
    expect(await screen.findByText("Parents' evening")).toBeTruthy();
  });

  it("shows a status skeleton and no Loading text on first mount, and the cached week on a second mount", async () => {
    let release: () => void = () => undefined;
    const hooks: { gate?: Promise<unknown> } = { gate: new Promise<void>((resolve) => { release = resolve; }) };
    const api = client(world(), hooks);
    const first = render(<MyCalendar client={api} />);
    const skeleton = screen.getByRole("status", { name: "Loading your calendar" });
    expect(skeleton.getAttribute("aria-busy")).toBe("true");
    expect(document.body.textContent).not.toMatch(/Loading/);
    release();
    await screen.findByText("Clinic shift");
    first.unmount();
    let hold: () => void = () => undefined;
    hooks.gate = new Promise<void>((resolve) => { hold = resolve; });
    const again = render(<MyCalendar client={api} />);
    expect(screen.queryByRole("status", { name: "Loading your calendar" })).toBeNull();
    expect(screen.getByText("Clinic shift")).toBeTruthy();
    hold();
    again.unmount();
  });

  it("adds a plan through the plans page and comes back here", async () => {
    render(<MyCalendar client={client()} />);
    await screen.findByText("Clinic shift");
    fireEvent.click(screen.getByRole("button", { name: "Add a plan" }));
    expect(location.pathname + location.search).toBe("/app/plans?from=my-calendar");
  });

  it("goes back to Settings and to Places from the notice", async () => {
    render(<MyCalendar client={client()} />);
    await screen.findByText("Clinic shift");
    fireEvent.click(screen.getByRole("button", { name: /2 places with no travel time/ }));
    expect(location.pathname + location.search).toBe("/app/places?from=my-calendar");
    fireEvent.click(screen.getByRole("button", { name: "Back to Settings" }));
    expect(location.pathname).toBe("/app/settings");
  });

  it("shows the same page on a laptop", async () => {
    render(<MyCalendarDesktop client={client()} />);
    await screen.findByText("Clinic shift");
    expect(screen.getByRole("heading", { level: 1, name: "Your calendar" })).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: /Pick up Kofi/ }));
    expect((await screen.findByLabelText("What") as HTMLInputElement).value).toBe("Pick up Kofi");
    noSeed();
  });

  it("opens Places from the notice on a laptop with its origin", async () => {
    render(<MyCalendarDesktop client={client()} />);
    await screen.findByText("2 places with no travel time");
    fireEvent.click(screen.getByRole("button", { name: "Add" }));
    expect(location.pathname + location.search).toBe("/app/places?from=my-calendar");
  });

  it("goes to Settings from the laptop crumb without a page load", async () => {
    render(<MyCalendarDesktop client={client()} />);
    await screen.findByText("Clinic shift");
    const notPrevented = fireEvent.click(screen.getAllByRole("link", { name: "Settings" }).find((a) => !a.closest("nav"))!);
    expect(notPrevented).toBe(false);
    expect(location.pathname).toBe("/app/settings");
    noSeed();
  });
});

describe("Settings entry and plan origin", () => {
  it("has one Your calendar row that opens the page, and no old link or by-hand rows", async () => {
    render(<Settings client={client()} />);
    const button = await screen.findByRole("button", { name: /calendar.example.org, synced 12 min ago/ });
    expect(button.textContent).toContain("Your calendar");
    expect(screen.queryByText("Calendar link")).toBeNull();
    expect(screen.queryByText("Plans added by hand")).toBeNull();
    fireEvent.click(button);
    expect(location.pathname).toBe("/app/my-calendar");
    noSeed();
  });

  it("has the same single row on a laptop", async () => {
    render(<SettingsDesktop client={client()} />);
    const open = await screen.findByRole("button", { name: /calendar.example.org, synced 12 min ago/ });
    expect(screen.queryByText("Plans added by hand")).toBeNull();
    fireEvent.click(open);
    expect(location.pathname).toBe("/app/my-calendar");
  });

  it("opens plans from the page: Back and Done return to Your calendar", async () => {
    window.history.replaceState(null, "", "/app/plans?from=my-calendar");
    render(<AddPlans client={client()} />);
    await screen.findByText("New plan");
    expect(screen.queryByText(/of 3/)).toBeNull();
    fireEvent.click(screen.getByRole("button", { name: "Back" }));
    expect(location.pathname).toBe("/app/my-calendar");
    window.history.replaceState(null, "", "/app/plans?from=my-calendar");
    fireEvent.click(screen.getByRole("button", { name: "Done" }));
    expect(location.pathname).toBe("/app/my-calendar");
  });

  it("after adding a plan from Your calendar goes straight back, not through the calendar page", async () => {
    window.history.replaceState(null, "", "/app/plans?from=my-calendar");
    const api = client();
    api.post.mockImplementation(async (path: string) => path === "/me/commitments" ? { commitments: [row("m|1", "Violin", DAY, "09:00", "10:00", { source: "manual" })] } : {});
    render(<AddPlans client={api} />);
    await screen.findByText("New plan");
    fireEvent.change(screen.getByLabelText("What"), { target: { value: "Violin" } });
    fireEvent.change(screen.getByLabelText("From"), { target: { value: "09:00" } });
    fireEvent.change(screen.getByLabelText("To"), { target: { value: "10:00" } });
    await waitFor(() => expect((screen.getByRole("button", { name: "Add plan" }) as HTMLButtonElement).disabled).toBe(false));
    fireEvent.click(screen.getByRole("button", { name: "Add plan" }));
    await waitFor(() => expect(location.pathname).toBe("/app/my-calendar"));
  });

  it("opens the calendar link screen from the page without a step counter or Skip, and Back returns", async () => {
    window.history.replaceState(null, "", "/app/calendar?from=my-calendar");
    render(<Calendar client={client(world({ connected: false }))} />);
    await screen.findByLabelText("Paste your calendar link");
    expect(screen.queryByText("1 of 3")).toBeNull();
    expect(screen.queryByRole("button", { name: "Skip for now" })).toBeNull();
    fireEvent.click(screen.getByRole("button", { name: "Back" }));
    expect(location.pathname).toBe("/app/my-calendar");
    expect(window.localStorage.length + window.sessionStorage.length).toBe(0);
  });
});
