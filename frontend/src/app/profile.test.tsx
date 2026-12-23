import { cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import App from "../App";
import { ApiError, type Api } from "./api";
import { LaptopShell, Sidebar } from "./LaptopShell";
import { Profile, ProfileDesktop } from "./Profile";
import { Settings } from "./Settings";
import { SettingsDesktop } from "./SettingsDesktop";

afterEach(() => { cleanup(); vi.unstubAllGlobals(); window.history.replaceState(null, "", "/"); });

const cover = (by_id: string, by: string, for_id: string, whom: string, date: string, reason: string | null) => ({ date, by_id, by, for_id, for: whom, reason });
const HISTORY = [
  cover("priya", "Priya", "arun", "Arun", "2026-12-12", "Not mine"),
  cover("kofi", "Kofi", "priya", "Priya", "2026-12-11", "Arun’s school pickup"),
  cover("ravi", "Ravi", "kofi", "Kofi", "2026-12-09", "Mira’s clinic visit"),
  cover("priya", "Priya", "kofi", "Kofi", "2026-11-28", null),
  cover("kofi", "Kofi", "mira", "Mira", "2026-11-01", "Too old to show"),
];

function family(options: { history?: typeof HISTORY; role?: string | null; patch?: () => Promise<unknown> } = {}) {
  const me = { name: "Kofi", role: options.role === undefined ? "dad" : options.role, can_drive: true };
  const patch = vi.fn(async (_path: string, body: object) => { if (options.patch) await options.patch(); Object.assign(me, body); return {}; });
  const client = {
    token: () => "t",
    get: vi.fn(async (path: string) => {
      if (path === "/me") return { person_id: "kofi", name: me.name, admin: false, household_name: "Our family" };
      if (path === "/household/graph") return { nodes: [{ data: { id: "kofi", type: "Person", ...me } }, { data: { id: "priya", type: "Person", name: "Priya", role: "mom", can_drive: true } }] };
      if (path === "/ledger") {
        const history = options.history ?? HISTORY;
        // The family's list is capped, so your own covers come apart in `mine`.
        return { people: [], history: [], mine: history.filter((e) => e.by_id === "kofi" || e.for_id === "kofi").slice(0, 3) };
      }
      if (path === "/me/inbox") return { items: [] };
      if (path === "/me/calendar-link") return { connected: false };
      if (path === "/me/notes") return { notes: [] };
      if (path === "/me/devices") return [];
      return {};
    }),
    patch,
    stream: () => new Promise(() => {}),
  } as unknown as Api;
  return { client, patch };
}
const heading = (name: string) => screen.findByRole("heading", { level: 1, name });
async function openEdit() {
  await heading("Kofi");
  const edit = screen.getByRole("button", { name: "Edit" });
  edit.focus();
  fireEvent.click(edit);
  return { edit, sheet: within(await screen.findByRole("dialog")) };
}
const type = (sheet: ReturnType<typeof within>, label: string, value: string) => fireEvent.change(sheet.getByLabelText(label), { target: { value } });
const NAME = "What does your family call you?";
const ROLE = "Who are you to them?";

describe.each([["phone", Profile], ["laptop", ProfileDesktop]])("You on a %s", (_form, Screen) => {
  it("shows who you are and only your newest three covers, from both sides", async () => {
    render(<Screen client={family().client} />);
    await heading("Kofi");
    expect(screen.getByText("dad in Our family")).toBeTruthy();
    expect(screen.getByRole("switch", { name: "I can drive" }).getAttribute("aria-checked")).toBe("true");
    for (const line of ["You covered for Priya", "Ravi covered for you", "Priya covered for you", "Arun’s school pickup", "Mira’s clinic visit"]) expect(screen.getByText(line)).toBeTruthy();
    for (const other of ["Priya covered for Arun", "Not mine", "You covered for Mira", "Too old to show"]) expect(screen.queryByText(other)).toBeNull();
    expect(screen.getByRole("link", { name: "Everyone’s covers" }).getAttribute("href")).toBe("/app/covered");
  });

  it("says when there are no covers yet, and leaves a missing role out", async () => {
    const { container } = render(<Screen client={family({ history: [], role: null }).client} />);
    await heading("Kofi");
    expect(screen.getByText("No covers yet. When someone steps in, it shows up here.")).toBeTruthy();
    expect(screen.getByText("in Our family")).toBeTruthy();
    expect(container.textContent).not.toContain("null");
  });
});

describe("About you", () => {
  it("sends only what changed, shows the new name everywhere and gives focus back to Edit", async () => {
    const { client, patch } = family();
    render(<><Profile client={client} /><Sidebar client={client} /></>);
    const { edit, sheet } = await openEdit();
    expect((sheet.getByLabelText(ROLE) as HTMLInputElement).value).toBe("dad");
    type(sheet, NAME, "  Kwame ");
    fireEvent.click(sheet.getByRole("button", { name: "Save" }));
    await waitFor(() => expect(screen.queryByRole("dialog")).toBeNull());
    expect(patch).toHaveBeenCalledWith("/household/people/kofi", { name: "Kwame" });
    expect(await heading("Kwame")).toBeTruthy();
    await waitFor(() => expect(within(screen.getByRole("list", { name: "People" })).getByText("Kwame")).toBeTruthy());
    expect(document.activeElement).toBe(edit);
  });

  it("closes without a request when nothing changed", async () => {
    const { client, patch } = family();
    render(<Profile client={client} />);
    const { sheet } = await openEdit();
    fireEvent.click(sheet.getByRole("button", { name: "Save" }));
    await waitFor(() => expect(screen.queryByRole("dialog")).toBeNull());
    expect(patch).not.toHaveBeenCalled();
  });

  it.each([["a blank name", "   "], ["a name over 40 characters", "K".repeat(41)]])("refuses %s", async (_what, name) => {
    const { client, patch } = family();
    render(<Profile client={client} />);
    const { sheet } = await openEdit();
    type(sheet, NAME, name);
    fireEvent.click(sheet.getByRole("button", { name: "Save" }));
    expect((await sheet.findByRole("alert")).textContent).toContain("40");
    expect(patch).not.toHaveBeenCalled();
  });

  it("keeps what was typed when a fix is running, and says to try again", async () => {
    let fail!: (reason: unknown) => void;
    const { client } = family({ patch: () => new Promise((_resolve, reject) => { fail = reject; }) });
    render(<Profile client={client} />);
    const { sheet } = await openEdit();
    type(sheet, ROLE, "papa");
    fireEvent.click(sheet.getByRole("button", { name: "Save" }));
    await waitFor(() => expect((sheet.getByRole("button", { name: "Saving..." }) as HTMLButtonElement).disabled).toBe(true));
    fail(new ApiError(409, "a run is already in progress"));
    expect((await sheet.findByRole("alert")).textContent).toBe("wegotchu is working on a fix. Try again in a minute.");
    expect((sheet.getByLabelText(ROLE) as HTMLInputElement).value).toBe("papa");
  });
});

describe("I can drive", () => {
  it("shows the new state at once and goes back when the save fails", async () => {
    let fail!: (reason: unknown) => void;
    const { client, patch } = family({ patch: () => new Promise((_resolve, reject) => { fail = reject; }) });
    render(<Profile client={client} />);
    await heading("Kofi");
    const drive = screen.getByRole("switch", { name: "I can drive" });
    fireEvent.click(drive);
    await waitFor(() => expect(drive.getAttribute("aria-checked")).toBe("false"));
    expect(patch).toHaveBeenCalledWith("/household/people/kofi", { can_drive: false });
    fail(new ApiError(409, "a run is already in progress"));
    await waitFor(() => expect(drive.getAttribute("aria-checked")).toBe("true"));
    expect(screen.getByRole("alert").textContent).toBe("wegotchu is working on a fix. Try again in a minute.");
  });
});

describe("ways in", () => {
  it.each([["phone", Settings], ["laptop", SettingsDesktop]])("the name at the top of Settings on a %s opens You", async (_form, Screen) => {
    render(<Screen client={family().client} />);
    const link = await screen.findByRole("link", { name: /Kofi.*dad/ });
    expect(link.getAttribute("href")).toBe("/app/profile");
    fireEvent.click(link);
    expect(window.location.pathname).toBe("/app/profile");
  });

  it("the letter in the laptop title bar is a link named You", async () => {
    render(<LaptopShell active="Settings" client={family().client}>x</LaptopShell>);
    fireEvent.click(await screen.findByRole("link", { name: "You" }));
    expect(window.location.pathname).toBe("/app/profile");
  });

  it("/app/profile draws the page, and Back goes to Settings", async () => {
    window.history.replaceState(null, "", "/app/profile");
    vi.stubGlobal("matchMedia", () => ({ matches: false, addEventListener: () => {}, removeEventListener: () => {} }));
    vi.stubGlobal("fetch", vi.fn(() => new Promise(() => {})));
    render(<App />);
    fireEvent.click(await screen.findByRole("button", { name: "Back to Settings" }));
    expect(window.location.pathname).toBe("/app/settings");
  });
});
