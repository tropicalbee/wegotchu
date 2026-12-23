import { cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import App from "../App";
import type { Api } from "./api";
import { Household } from "./Household";
import { HouseholdDesktop } from "./HouseholdDesktop";

afterEach(() => { cleanup(); vi.unstubAllGlobals(); window.history.replaceState(null, "", "/"); });

const person = (id: string, name: string, extra: object = {}) => ({ id, name, role: "kin", has_agent: true, is_dependent: false, can_drive: true, joined: false, signed_in: false, admin: false, you: false, invite: "none", ...extra });
const PEOPLE = [
  person("priya", "Priya", { joined: true, signed_in: true, admin: true, you: true, invite: null }),
  person("kofi", "Kofi", { joined: true, signed_in: true, invite: null }),
  person("ravi", "Ravi", { joined: true, signed_in: false, invite: null }),
  person("mira", "Mira"),
  person("nadia", "Nadia", { invite: "waiting" }),
  person("omar", "Omar", { invite: "expired" }),
  person("arun", "Arun", { has_agent: false, is_dependent: true, joined: null, signed_in: null, invite: null }),
];
const LABELS: [string, string][] = [["Priya", "You, the admin"], ["Kofi", "Joined"], ["Ravi", "Signed out"], ["Mira", "Not invited yet"], ["Nadia", "Hasn’t joined yet"], ["Omar", "Invite expired"], ["Arun", "No phone. In every plan"]];

function family() {
  const get = vi.fn(async (path: string) => {
    if (path === "/household/admin") return { household_name: "The Mensahs", timezone: "Europe/London", people: PEOPLE, places_count: 5, places_without_travel: [] };
    if (path === "/household/usage") return { used: 36, limit: 400, resets_at: "2026-12-16T00:00:00Z" };
    if (path === "/me") return { person_id: "priya", name: "Priya", admin: true };
    if (path === "/household/graph") return { nodes: [] };
    if (path === "/me/inbox") return { items: [] };
    return {};
  });
  const post = vi.fn(async (path: string) => path === "/household/invites" ? { code: "wgi_x" } : {});
  return { client: { get, post, patch: vi.fn(async () => ({})), token: () => "t", stream: () => new Promise(() => {}) } as unknown as Api, post };
}
const row = (name: string) => screen.getByRole("button", { name: new RegExp(`^.?${name}`) });
const panel = (name: string) => screen.getByRole("dialog", { name });
async function open(name: string) {
  await screen.findByRole("heading", { level: 1, name: "The Mensahs" });
  row(name).focus();
  fireEvent.click(row(name));
  return within(await screen.findByRole("dialog", { name }));
}

describe.each([["phone", Household], ["laptop", HouseholdDesktop]])("family labels on a %s", (_form, Screen) => {
  it("says only what the app knows about each person", async () => {
    const { container } = render(<Screen client={family().client} />);
    await screen.findByRole("heading", { level: 1, name: "The Mensahs" });
    for (const [name, label] of LABELS) expect(within(row(name)).getByText(label)).toBeTruthy();
    expect(container.textContent).not.toMatch(/invited, |opened/i);
  });
});

describe("laptop family page", () => {
  it("counts who is still to join and shows the four sections", async () => {
    render(<HouseholdDesktop client={family().client} />);
    expect(await screen.findByText("7 people, 3 still to join")).toBeTruthy();
    for (const name of ["People", "Places", "AI use today", "Recovery code"]) expect(screen.getByRole("heading", { level: 2, name })).toBeTruthy();
    expect(screen.getByText("When calls run out, new fixes wait until midnight. Family chat is free.")).toBeTruthy();
    expect(screen.getByRole("button", { name: "Add someone" })).toBeTruthy();
  });

  it("opens Places saying it came from the family page", async () => {
    render(<HouseholdDesktop client={family().client} />);
    fireEvent.click(await screen.findByRole("button", { name: /Places and travel times/ }));
    expect(location.pathname + location.search).toBe("/app/places?from=family");
  });

  it("opens a person at the side, switches on another row and gives focus back on Escape", async () => {
    render(<HouseholdDesktop client={family().client} />);
    await open("Kofi");
    row("Mira").focus();
    fireEvent.pointerDown(row("Mira"));
    fireEvent.click(row("Mira"));
    expect(panel("Mira")).toBeTruthy();
    expect(screen.queryByRole("dialog", { name: "Kofi" })).toBeNull();
    fireEvent.click(within(panel("Mira")).getByRole("button", { name: "Close" }));
    await waitFor(() => expect(screen.queryByRole("dialog")).toBeNull());
    await waitFor(() => expect(document.activeElement).toBe(row("Mira")));
    await open("Kofi");
    fireEvent.keyDown(document.activeElement!, { key: "Escape" });
    await waitFor(() => expect(screen.queryByRole("dialog")).toBeNull());
    await waitFor(() => expect(document.activeElement).toBe(row("Kofi")));
  });

  it("copies a new link and says Copied", async () => {
    const share = vi.fn(async () => {});
    const writeText = vi.fn(async () => {});
    vi.stubGlobal("navigator", { onLine: true, share, clipboard: { writeText } });
    vi.stubGlobal("isSecureContext", true);
    render(<HouseholdDesktop client={family().client} />);
    const side = await open("Mira");
    fireEvent.click(side.getByRole("button", { name: "Copy" }));
    expect(await side.findByRole("button", { name: "Copied" })).toBeTruthy();
    expect(writeText).toHaveBeenCalledWith(expect.stringContaining("/app/join#code=wgi_x"));
    expect(share).not.toHaveBeenCalled();
  });

  it("offers no link for someone signed in, and says what to do", async () => {
    render(<HouseholdDesktop client={family().client} />);
    const side = await open("Kofi");
    expect(side.queryByRole("button", { name: "Copy" })).toBeNull();
    expect(side.getByText("Lost their phone? Sign Kofi out everywhere first, then a new link works.")).toBeTruthy();
    for (const name of ["Ravi", "Mira", "Nadia", "Omar"]) {
      fireEvent.click(row(name));
      expect(within(panel(name)).getByRole("button", { name: "Copy" })).toBeTruthy();
    }
  });

  it("moves focus into the panel when another person is opened", async () => {
    render(<HouseholdDesktop client={family().client} />);
    await open("Kofi");
    row("Mira").focus();
    fireEvent.pointerDown(row("Mira"));
    fireEvent.click(row("Mira"));
    await waitFor(() => expect(panel("Mira").contains(document.activeElement)).toBe(true));
  });

  it("asks a second time before signing someone out", async () => {
    const { client, post } = family();
    render(<HouseholdDesktop client={client} />);
    const side = await open("Kofi");
    fireEvent.click(side.getByRole("button", { name: "Sign Kofi out everywhere" }));
    expect(side.getByText("Sign Kofi out of every device?")).toBeTruthy();
    expect(post).not.toHaveBeenCalled();
    fireEvent.click(side.getByRole("button", { name: "Sign out everywhere" }));
    await waitFor(() => expect(post).toHaveBeenCalledWith("/household/people/kofi/revoke-tokens", {}));
  });

  it("opens the edit sheet for the person in the panel", async () => {
    render(<HouseholdDesktop client={family().client} />);
    const side = await open("Kofi");
    fireEvent.click(side.getByRole("button", { name: /Name, role and driving/ }));
    expect((await screen.findByDisplayValue("Kofi"))).toBeTruthy();
    expect(screen.queryByRole("dialog", { name: "Kofi" })).toBeNull();
  });

  it.each([["phone", false, "Back to settings"], ["laptop", true, "Family thread"]])("/app/family draws the %s form", async (_form, wide, name) => {
    window.history.replaceState(null, "", "/app/family");
    vi.stubGlobal("matchMedia", () => ({ matches: wide, addEventListener: () => {}, removeEventListener: () => {} }));
    vi.stubGlobal("fetch", vi.fn(() => new Promise(() => {})));
    render(<App />);
    expect((await screen.findAllByRole(wide ? "link" : "button", { name: name as string })).length).toBeGreaterThan(0);
    if (wide) expect(screen.queryByRole("button", { name: "Back to settings" })).toBeNull();
  });
});
