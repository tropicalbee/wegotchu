import { cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { Household } from "./Household";
import { Settings } from "./Settings";
import { ApiError, type Api } from "./api";

afterEach(() => { cleanup(); vi.restoreAllMocks(); vi.unstubAllGlobals(); window.history.replaceState(null, "", "/app/family"); });

function fixture() {
  return {
    household_name: "The Patel household", timezone: "Asia/Kolkata", places_count: 3,
    places_without_travel: [{ id: "studio", name: "Studio" }],
    people: [
      { id: "priya", name: "Priya", role: "Parent", has_agent: true, is_dependent: false, can_drive: true, joined: true, signed_in: true, admin: true, you: true },
      { id: "nikhil", name: "Nikhil", role: "Partner", has_agent: true, is_dependent: false, can_drive: true, joined: true, signed_in: true, admin: false, you: false },
      { id: "amira", name: "Amira", role: "Sibling", has_agent: true, is_dependent: false, can_drive: false, joined: false, signed_in: false, admin: false, you: false },
      { id: "rohan", name: "Rohan", role: "Child", has_agent: false, is_dependent: true, can_drive: false, joined: null, signed_in: null, admin: false, you: false },
    ],
  };
}

function client(options: { limit?: number; missing?: boolean; denied?: boolean } = {}) {
  const admin = fixture();
  if (!options.missing) admin.places_without_travel = [];
  const get = vi.fn(async (path: string) => {
    if (path === "/household/admin") { if (options.denied) throw new ApiError(403, "admin required"); return structuredClone(admin); }
    if (path === "/household/usage") return { used: 112, limit: options.limit ?? 400, resets_at: "2026-12-16T00:00:00+05:30" };
    if (path === "/me") return { person_id: "priya", name: "Priya", admin: !options.denied };
    if (path === "/household/graph") return { nodes: admin.people.map((p) => ({ data: { id: p.id, name: p.name, role: p.role, type: "Person" } })), edges: [] };
    if (path === "/me/calendar-link") return { connected: false, host: null, last_synced_at: null, last_error: null };
    if (path === "/me/commitments") return { commitments: [] };
    if (path === "/me/notes") return { notes: [] };
    if (path === "/google/status") return { configured: false, connected: false };
    if (path === "/me/devices") return [];
    throw new Error(`Unexpected route ${path}`);
  });
  const post = vi.fn(async (path: string) => {
    if (path.endsWith("/revoke-tokens")) { admin.people[1].signed_in = false; return { revoked: 2 }; }
    if (path === "/household/invites") return { code: "wgi_test" };
    if (path === "/me/recovery-code") return { recovery_code: "wgr_private-test" };
    return {};
  });
  return { api: { get, post, patch: vi.fn(async () => ({})), token: () => "token" } as unknown as Api, admin };
}

describe("admin family screen", () => {
  it("renders server people with no seed names, makes own row inert and uses live places/usage", async () => {
    const { api } = client();
    render(<Household client={api} />);
    const own = await screen.findByRole("button", { name: /Priya/ });
    expect((own as HTMLButtonElement).disabled).toBe(true);
    for (const name of ["Sarah", "William", "Ellie", "Emma", "Sophie"]) expect(screen.queryByText(new RegExp(name))).toBeNull();
    expect(screen.getByText("3 places")).toBeTruthy();
    expect(screen.getByText("Asia/Kolkata")).toBeTruthy();
    expect(screen.queryByText(/places have no travel times yet/)).toBeNull();
    const meter = screen.getByRole("meter");
    expect(meter.getAttribute("aria-valuenow")).toBe("112");
    expect(meter.getAttribute("aria-valuemax")).toBe("400");
    expect(parseFloat((meter.firstElementChild as HTMLElement).style.width)).toBeCloseTo(28);
  });

  it("shows the exact allowed action rows for joined adults, invitees and children", async () => {
    const { api } = client();
    render(<Household client={api} />);
    fireEvent.click(await screen.findByRole("button", { name: /Nikhil/ }));
    let dialog = screen.getByRole("dialog");
    expect(within(dialog).queryByRole("button", { name: /Send a new link/ })).toBeNull();
    expect(within(dialog).getByText("Lost their phone? Sign Nikhil out everywhere first, then a new link works.")).toBeTruthy();
    expect(within(dialog).getByRole("button", { name: /Name, role and driving/ })).toBeTruthy();
    expect(within(dialog).getByRole("button", { name: /Sign Nikhil out everywhere/ })).toBeTruthy();
    fireEvent.click(within(dialog).getByRole("button", { name: "Close" }));
    fireEvent.click(screen.getByRole("button", { name: /Amira/ }));
    dialog = screen.getByRole("dialog");
    expect(within(dialog).getByRole("button", { name: /Send a new link/ })).toBeTruthy();
    expect(within(dialog).queryByRole("button", { name: /out everywhere/ })).toBeNull();
    fireEvent.click(within(dialog).getByRole("button", { name: "Close" }));
    fireEvent.click(screen.getByRole("button", { name: /Rohan/ }));
    dialog = screen.getByRole("dialog");
    expect(within(dialog).queryByRole("button", { name: /Send a new link/ })).toBeNull();
    expect(within(dialog).getByRole("button", { name: /Name, role and driving/ })).toBeTruthy();
    expect(within(dialog).queryByRole("button", { name: /out everywhere/ })).toBeNull();
  });

  it("requires an in-place confirmation and refetches the signed-out row", async () => {
    const { api } = client();
    render(<Household client={api} />);
    fireEvent.click(await screen.findByRole("button", { name: /Nikhil/ }));
    fireEvent.click(screen.getByRole("button", { name: "Sign Nikhil out everywhere" }));
    expect(api.post).not.toHaveBeenCalled();
    expect(screen.getByText("Sign Nikhil out of every device?")).toBeTruthy();
    const confirm = screen.getByRole("button", { name: "Sign out everywhere" });
    fireEvent.click(confirm); fireEvent.click(confirm);
    await waitFor(() => expect(api.post).toHaveBeenCalledTimes(1));
    expect(api.post).toHaveBeenCalledWith("/household/people/nikhil/revoke-tokens", {});
    expect(await screen.findByText("Signed out")).toBeTruthy();
    expect(vi.mocked(api.get).mock.calls.filter(([path]) => path === "/household/admin")).toHaveLength(2);
    fireEvent.click(screen.getByRole("button", { name: /Nikhil/ }));
    expect(within(screen.getByRole("dialog")).queryByRole("button", { name: /out everywhere/ })).toBeNull();
  });

  it("PATCHes only fields changed in the reused edit sheet", async () => {
    const { api } = client();
    render(<Household client={api} />);
    fireEvent.click(await screen.findByRole("button", { name: /Nikhil/ }));
    fireEvent.click(screen.getByRole("button", { name: /Name, role and driving/ }));
    fireEvent.change(screen.getByLabelText("Name"), { target: { value: "Nikhil Rao" } });
    fireEvent.click(screen.getByRole("button", { name: "Save" }));
    await waitFor(() => expect(api.patch).toHaveBeenCalledWith("/household/people/nikhil", { name: "Nikhil Rao" }));
  });

  it("handles unlimited usage without a meter and shows live travel gaps", async () => {
    const { api } = client({ limit: 0, missing: true });
    render(<Household client={api} />);
    expect(await screen.findByText("112 calls, no daily limit")).toBeTruthy();
    expect(screen.queryByRole("meter")).toBeNull();
    expect(screen.getByText("1 place has no travel times yet")).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: /Places and travel times/ }));
    expect(location.pathname + location.search).toBe("/app/places?from=family");
  });

  it("redirects a non-admin and hides the Settings family row", async () => {
    const { api } = client({ denied: true });
    render(<Household client={api} />);
    await waitFor(() => expect(location.pathname).toBe("/app/settings"));
    cleanup();
    render(<Settings client={api} />);
    await waitFor(() => expect(api.get).toHaveBeenCalledWith("/me"));
    expect(screen.queryByRole("button", { name: "Family" })).toBeNull();
  });

  it("shows the Family row to an admin and displays a real rotated recovery code", async () => {
    const { api } = client();
    render(<Settings client={api} />);
    fireEvent.click(await screen.findByRole("button", { name: "Family" }));
    expect(location.pathname).toBe("/app/family");
    cleanup();
    render(<Household client={api} />);
    fireEvent.click(await screen.findByRole("button", { name: /Recovery code/ }));
    expect(await screen.findByText("wgr_private-test")).toBeTruthy();
    expect(api.post).toHaveBeenCalledWith("/me/recovery-code", {});
    fireEvent.click(screen.getByRole("button", { name: "I saved it" }));
    expect(await screen.findByText("The Patel household")).toBeTruthy();
  });

  it("gives a new link to someone signed out, and scopes copied state to its person", async () => {
    const { api, admin } = client();
    admin.people[1].signed_in = false;
    const copy = vi.fn(async () => undefined);
    vi.stubGlobal("navigator", { onLine: true, clipboard: { writeText: copy } });
    render(<Household client={api} />);
    fireEvent.click(await screen.findByRole("button", { name: /Nikhil/ }));
    fireEvent.click(screen.getByRole("button", { name: /Send a new link/ }));
    await screen.findByRole("button", { name: /Copied/ });
    fireEvent.click(screen.getByRole("button", { name: /Copied/ }));
    await waitFor(() => expect(vi.mocked(api.post).mock.calls.filter(([path]) => path === "/household/invites")).toHaveLength(2));
    fireEvent.click(screen.getByRole("button", { name: "Close" }));
    fireEvent.click(screen.getByRole("button", { name: /Amira/ }));
    expect(screen.queryByRole("button", { name: /Copied/ })).toBeNull();
    expect(screen.getByRole("button", { name: /Send a new link/ })).toBeTruthy();
  });

  it("reloads after a new link, so Not invited yet becomes Hasn’t joined yet", async () => {
    const { api, admin } = client();
    const amira = admin.people[2] as { invite?: string };
    amira.invite = "none";
    vi.mocked(api.post).mockImplementation(async () => { amira.invite = "waiting"; return { code: "wgi_new" }; });
    vi.stubGlobal("navigator", { onLine: true, clipboard: { writeText: vi.fn(async () => undefined) } });
    render(<Household client={api} />);
    fireEvent.click(await screen.findByRole("button", { name: /Amira.*Not invited yet/ }));
    fireEvent.click(screen.getByRole("button", { name: /Send a new link/ }));
    expect(await within(await screen.findByRole("dialog")).findByText(/Hasn’t joined yet/)).toBeTruthy();
  });

  it("opens the edit sheet without an old save error", async () => {
    const { api } = client();
    vi.mocked(api.patch).mockRejectedValueOnce(new ApiError(409, "that name is taken"));
    render(<Household client={api} />);
    fireEvent.click(await screen.findByRole("button", { name: /Nikhil/ }));
    fireEvent.click(screen.getByRole("button", { name: /Name, role and driving/ }));
    fireEvent.change(screen.getByLabelText("Name"), { target: { value: "Amira" } });
    fireEvent.click(screen.getByRole("button", { name: "Save" }));
    await screen.findByText("that name is taken");
    fireEvent.click(screen.getByRole("button", { name: "Close" }));
    fireEvent.click(await screen.findByRole("button", { name: /Amira/ }));
    fireEvent.click(screen.getByRole("button", { name: /Name, role and driving/ }));
    expect(screen.queryByText("that name is taken")).toBeNull();
  });
});
