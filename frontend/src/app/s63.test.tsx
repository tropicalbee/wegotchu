import { act, cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import App from "../App";
import { AddPlans } from "./AddPlans";
import { Calendar } from "./Calendar";
import { Invites } from "./Invites";
import { SignedOut } from "./Access";
import { Sidebar } from "./LaptopShell";
import * as shell from "./LaptopShell";
import { StartFamily } from "./StartFamily";
import { Thread } from "./Thread";
import { Understood } from "./Understood";
import { ApiError, type Api } from "./api";

const SEED = ["Sarah", "William", "Ellie", "Emma", "Sophie"];
const noSeed = () => { for (const name of SEED) expect(document.body.textContent ?? "").not.toContain(name); };

beforeEach(() => { window.sessionStorage.clear(); window.localStorage.clear(); window.history.replaceState(null, "", "/"); });
afterEach(() => { cleanup(); vi.restoreAllMocks(); window.history.replaceState(null, "", "/"); });

const plan = { id: "p1", title: "Violin practice", start: "2026-12-15T09:00:00+05:30", end: "2026-12-15T10:00:00+05:30", source: "manual" };
const people = [
  { person_id: "priya", name: "Priya", role: "Parent", has_calendar: true, has_agent: true, joined: true, is_dependent: false },
  { person_id: "nikhil", name: "Nikhil", role: "Partner", has_calendar: false, has_agent: true, joined: false, is_dependent: false },
];

function client(over: { admin?: boolean; commitments?: unknown[]; hasCalendar?: boolean } = {}) {
  return {
    token: () => "token", session: () => ({ token: true, person_id: "priya", admin: false }),
    get: vi.fn(async (path: string) => {
      if (path === "/me") return { person_id: "priya", name: "Priya", admin: over.admin ?? false };
      if (path === "/household/checklist") return { people: people.map((p) => p.person_id === "priya" ? { ...p, has_calendar: over.hasCalendar ?? true } : p), places_without_travel: [] };
      if (path === "/household/places") return { places: [], travel: [] };
      if (path === "/household/places/suggestions") return { suggestions: [] };
      if (path === "/setup/status") return { state: "done", household_name: "The Patels" };
      if (path === "/me/commitments") return { commitments: over.commitments ?? [] };
      if (path === "/ledger") return { day: "2026-12-15", people: [] };
      if (path === "/builder/pending") return { priya: [] };
      if (path === "/me/inbox") return { items: [], running_run_id: null };
      if (path.startsWith("/thread")) return { items: [], next_before: null };
      if (path === "/household/graph") return { nodes: [{ data: { id: "priya", name: "Priya", type: "Person" } }], edges: [] };
      throw new Error(`Unexpected route ${path}`);
    }),
    post: vi.fn(async (path: string) => path === "/me/commitments" ? { commitments: [plan] } : {}),
    put: vi.fn(async () => ({})),
    stream: vi.fn(async (_p: string, _c: unknown, signal: AbortSignal) => { await new Promise<void>((r) => signal.addEventListener("abort", () => r(), { once: true })); }),
    join: vi.fn(async () => undefined), download: vi.fn(),
  } as unknown as Api;
}

describe("S63 stale banner", () => {
  it("shows the count once after add, never on a later fresh mount", async () => {
    const api = client();
    const first = render(<AddPlans client={api} />);
    await screen.findByText("New plan");
    fireEvent.change(screen.getByLabelText("What"), { target: { value: "Violin practice" } });
    fireEvent.change(screen.getByLabelText("From"), { target: { value: "09:00" } });
    fireEvent.change(screen.getByLabelText("To"), { target: { value: "10:00" } });
    await waitFor(() => expect((screen.getByRole("button", { name: "Add plan" }) as HTMLButtonElement).disabled).toBe(false));
    fireEvent.click(screen.getByRole("button", { name: "Add plan" }));
    await waitFor(() => expect(location.pathname).toBe("/app/calendar"));
    first.unmount();
    const right = render(<Calendar client={api} />);
    expect(await screen.findByText("Added 1 plan")).toBeTruthy();
    right.unmount();
    render(<Calendar client={api} />);
    await screen.findByLabelText("Paste your calendar link");
    expect(screen.queryByText(/Added/)).toBeNull();
    expect(screen.getByRole("button", { name: "Connect calendar" })).toBeTruthy();
    noSeed();
  });
});

describe("S63 settings origin", () => {
  it("Calendar from settings hides the step counter and Skip, and Back goes to settings", async () => {
    window.history.replaceState(null, "", "/app/calendar?from=settings");
    render(<Calendar client={client()} />);
    await screen.findByLabelText("Paste your calendar link");
    expect(screen.queryByText("1 of 3")).toBeNull();
    expect(screen.queryByRole("button", { name: "Skip for now" })).toBeNull();
    fireEvent.click(screen.getByRole("button", { name: "Back" }));
    expect(location.pathname).toBe("/app/settings");
    noSeed();
  });

  it("Calendar without the flag keeps the counter, Skip and Back to invites; skip records calendar_skipped", async () => {
    render(<Calendar client={client({ hasCalendar: false })} />);
    await screen.findByLabelText("Paste your calendar link");
    expect(screen.getByText("1 of 3")).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: "Back" }));
    expect(location.pathname).toBe("/app/invites");
    fireEvent.click(screen.getByRole("button", { name: "Skip for now" }));
    await waitFor(() => expect(location.pathname).toBe("/app/notes"));
    expect(window.localStorage.length + window.sessionStorage.length).toBeGreaterThan(0);
  });

  it("Calendar from settings: Continue after an import goes to settings and never marks calendar_skipped", async () => {
    window.history.replaceState(null, "", "/app/calendar?from=settings");
    const api = client({ hasCalendar: false });
    vi.mocked(api.put).mockResolvedValue({ imported: 2, updated: 0, removed: 0, unknown_locations: [] } as never);
    render(<Calendar client={api} />);
    fireEvent.change(await screen.findByLabelText("Paste your calendar link"), { target: { value: "https://x.test/a.ics" } });
    fireEvent.click(screen.getByRole("button", { name: "Connect calendar" }));
    fireEvent.click(await screen.findByRole("button", { name: "Continue" }));
    await waitFor(() => expect(location.pathname).toBe("/app/settings"));
    expect(window.localStorage.length + window.sessionStorage.length).toBe(0);
  });

  it("AddPlans from settings: Back and Done go to settings", async () => {
    window.history.replaceState(null, "", "/app/plans?from=settings");
    render(<AddPlans client={client()} />);
    await screen.findByText("New plan");
    fireEvent.click(screen.getByRole("button", { name: "Back" }));
    expect(location.pathname).toBe("/app/settings");
    window.history.replaceState(null, "", "/app/plans?from=settings");
    fireEvent.click(screen.getByRole("button", { name: "Done" }));
    expect(location.pathname).toBe("/app/settings");
  });

  it("AddPlans without the flag still goes back to the calendar", async () => {
    render(<AddPlans client={client()} />);
    await screen.findByText("New plan");
    fireEvent.click(screen.getByRole("button", { name: "Done" }));
    expect(location.pathname).toBe("/app/calendar");
  });

  it("Understood from settings hides the step counter, Back and confirm go to settings; without the flag it shows it and goes to notes", async () => {
    window.history.replaceState(null, "", "/app/understood?from=settings");
    const a = render(<Understood client={client()} />);
    await screen.findByText("Here’s what we understood");
    expect(screen.queryByText("2 of 3")).toBeNull();
    fireEvent.click(screen.getByRole("button", { name: "Back" }));
    expect(location.pathname).toBe("/app/settings");
    window.history.replaceState(null, "", "/app/understood?from=settings");
    fireEvent.click(screen.getByRole("button", { name: "Looks right" }));
    await waitFor(() => expect(location.pathname).toBe("/app/settings"));
    a.unmount();
    window.history.replaceState(null, "", "/app/understood");
    render(<Understood client={client()} />);
    await screen.findByText("2 of 3");
    fireEvent.click(screen.getByRole("button", { name: "Looks right" }));
    await waitFor(() => expect(location.pathname).toBe("/app/notes"));
  });
});

describe("S63 signed out", () => {
  it("joins with the typed code, goes to /app, offers the recovery code, back goes to join", async () => {
    const api = client();
    render(<SignedOut client={api} />);
    expect(screen.getByRole("button", { name: "I have a recovery code" })).toBeTruthy();
    const go = screen.getByRole("button", { name: "Continue" }) as HTMLButtonElement;
    expect(go.disabled).toBe(true);
    fireEvent.change(screen.getByLabelText("Link or code"), { target: { value: "  wgi_priya  " } });
    fireEvent.click(go);
    await waitFor(() => expect(api.join).toHaveBeenCalledWith("wgi_priya"));
    await waitFor(() => expect(location.pathname).toBe("/app"));
    window.history.replaceState(null, "", "/");
    fireEvent.click(screen.getByRole("button", { name: "Back" }));
    expect(location.pathname).toBe("/app/join");
  });

  it("shows the server's error text when the code is refused", async () => {
    const api = client();
    vi.mocked(api.join).mockRejectedValue(new ApiError(401, "That code did not work"));
    render(<SignedOut client={api} />);
    fireEvent.change(screen.getByLabelText("Link or code"), { target: { value: "bad" } });
    fireEvent.click(screen.getByRole("button", { name: "Continue" }));
    expect(await screen.findByText("That code did not work")).toBeTruthy();
    expect(location.pathname).not.toBe("/app");
  });
});

describe("S63 dead routes", () => {
  it.each(["/app/devices", "/app/recovery"])("%s no longer renders a screen", (path) => {
    window.history.replaceState(null, "", path);
    render(<App />);
    expect(screen.queryByText("Your devices")).toBeNull();
    expect(screen.queryByText("Save your recovery code")).toBeNull();
  });
});

describe("S63 thread header", () => {
  it("a non-admin sees Settings and no family link", async () => {
    render(<Thread client={client({ admin: false })} />);
    await screen.findByText("Tell the family what changed");
    expect(screen.getByRole("link", { name: "Settings" }).getAttribute("href")).toBe("/app/settings");
    expect(screen.queryByRole("link", { name: "Our family" })).toBeNull();
    noSeed();
  });
  it("an admin sees both", async () => {
    render(<Thread client={client({ admin: true })} />);
    await screen.findByText("Tell the family what changed");
    expect(screen.getByRole("link", { name: "Settings" }).getAttribute("href")).toBe("/app/settings");
    expect(screen.getByRole("link", { name: "Our family" }).getAttribute("href")).toBe("/app/family");
  });
});

describe("S63 small fixes", () => {
  it("AddPlans lists plan times as day and clock, not ISO", async () => {
    render(<AddPlans client={client({ commitments: [plan] })} />);
    expect(await screen.findByText("Tue 15 Dec, 09:00 to 10:00")).toBeTruthy();
    expect(document.body.textContent).not.toMatch(/\d{4}-\d{2}-\d{2}T/);
  });

  it("Invites footer button says Add your calendar", async () => {
    render(<Invites client={client()} />);
    expect(await screen.findByRole("button", { name: "Add your calendar" })).toBeTruthy();
    expect(screen.queryByRole("button", { name: "Open the family thread" })).toBeNull();
  });

  it("StartFamily person rows are not buttons", async () => {
    window.history.replaceState(null, "", "/app/start");
    render(<StartFamily client={client()} />);
    await screen.findByText("Nikhil");
    expect(screen.queryByRole("button", { name: /Nikhil/ })).toBeNull();
  });

  it("refreshFamily makes a renamed person appear without a new client", async () => {
    let name = "Priya";
    const api = client();
    const base = client().get;
    vi.mocked(api.get).mockImplementation(async (path: string) => path === "/household/graph" ? { nodes: [{ data: { id: "priya", name, type: "Person" } }], edges: [] } as never : base(path));
    render(<Sidebar client={api} />);
    expect(await screen.findByText("Priya", { selector: "span" })).toBeTruthy();
    name = "Priyanka";
    act(() => shell.refreshFamily(api));
    expect(await screen.findByText("Priyanka", { selector: "span" })).toBeTruthy();
    noSeed();
  });
});
