import { cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { ApiError, type Api } from "./api";
import { Places } from "./Places";

afterEach(() => { cleanup(); vi.restoreAllMocks(); window.history.replaceState(null, "", "/"); });

type Options = { without?: { id: string; name: string }[]; admin?: boolean; owner?: string | null; fail?: (path: string) => ApiError | undefined };
function setup({ admin = true, owner = null, fail, without = [] }: Options = {}) {
  const calls: [string, string, unknown][] = [];
  const places = [
    { id: "studio", name: "Studio", owner_id: owner },
    { id: "flat", name: "Flat", owner_id: null },
    { id: "pool", name: "Pool", owner_id: null },
    { id: "lab", name: "Lab", owner_id: null },
  ];
  const travel = [{ from_id: "flat", to_id: "studio", minutes: 15 }];
  const send = (method: string) => vi.fn(async (path: string, body: any) => {
    calls.push([method, path, body]);
    const error = fail?.(path);
    if (error) throw error;
    if (method === "PATCH") places[0].name = body.name;
    if (method === "PUT") {
      const [from_id, to_id] = [body.from_id, body.to_id].sort();
      const leg = travel.find((l) => l.from_id === from_id && l.to_id === to_id);
      if (leg) leg.minutes = body.minutes; else travel.push({ from_id, to_id, minutes: body.minutes });
    }
    return {};
  });
  const client = {
    token: () => "token", session: () => ({ token: true, person_id: "priya", admin }),
    get: vi.fn(async (path: string) => {
      if (path === "/me") return { person_id: "priya", name: "Priya", admin };
      if (path === "/household/checklist") return { people: [{ person_id: "priya", name: "Priya" }, { person_id: "kofi", name: "Kofi" }], places_without_travel: without };
      if (path === "/household/places") return structuredClone({ places, travel });
      if (path === "/household/places/suggestions") return { suggestions: [] };
      throw new Error(path);
    }),
    patch: send("PATCH"), put: send("PUT"), post: send("POST"),
  } as unknown as Api;
  render(<Places client={client} />);
  return { calls };
}

async function open(name = "Studio") {
  fireEvent.click(await screen.findByRole("button", { name: new RegExp(`^${name}`) }));
  return within(await screen.findByRole("dialog"));
}
type Dialog = Awaited<ReturnType<typeof open>>;
const row = (sheet: Dialog, name: string) => sheet.getByRole("button", { name: new RegExp(`^${name}(\\d|Not set)`) });
const chip = (sheet: Dialog, value: string) => sheet.getByRole("button", { name: value, exact: true } as never);
const rename = (sheet: Dialog, value: string) => fireEvent.change(sheet.getByLabelText("Name"), { target: { value } });
const save = (sheet: Dialog) => fireEvent.click(sheet.getByRole("button", { name: "Save" }));
const closed = () => waitFor(() => expect(screen.queryByRole("dialog")).toBeNull());

describe("S85 the place sheet", () => {
  it("shows the place, whose it is, and opens the first unset row only", async () => {
    setup();
    const sheet = await open();
    expect(sheet.getAllByRole("heading", { name: "Studio" }).length).toBeGreaterThan(0);
    expect(sheet.getByText("Everyone’s place")).toBeTruthy();
    expect(row(sheet, "Flat").textContent).toBe("Flat15 min");
    expect(row(sheet, "Pool").getAttribute("aria-expanded")).toBe("true");
    expect(row(sheet, "Lab").getAttribute("aria-expanded")).toBe("false");
    fireEvent.click(row(sheet, "Lab"));
    expect(row(sheet, "Pool").getAttribute("aria-expanded")).toBe("false");
    expect(row(sheet, "Lab").getAttribute("aria-expanded")).toBe("true");
  });

  it("sends only what changed, the name first", async () => {
    const { calls } = setup();
    const sheet = await open();
    rename(sheet, "  Dance studio ");
    fireEvent.click(chip(sheet, "20"));
    fireEvent.click(row(sheet, "Flat"));
    fireEvent.click(chip(sheet, "15"));
    save(sheet);
    await closed();
    expect(calls).toEqual([
      ["PATCH", "/household/places/studio", { name: "Dance studio" }],
      ["PUT", "/household/travel", { from_id: "pool", to_id: "studio", minutes: 20 }],
    ]);
  });

  it("closes without a call when nothing changed", async () => {
    const { calls } = setup();
    save(await open());
    await closed();
    expect(calls).toEqual([]);
  });

  it("keeps the rest when one call fails, says which, and does not repeat what was saved", async () => {
    let broken = true;
    const { calls } = setup({ fail: (path) => broken && path === "/household/travel" ? new ApiError(409, "a run is already in progress") : undefined });
    const sheet = await open();
    rename(sheet, "Dance studio");
    fireEvent.click(chip(sheet, "20"));
    save(sheet);
    await waitFor(() => expect(sheet.getByRole("alert").textContent).toBe("Time to Pool: wegotchu is working on a fix. Try again in a minute."));
    expect(row(sheet, "Pool").textContent).toBe("Pool20 min");
    broken = false;
    await waitFor(() => expect((sheet.getByRole("button", { name: "Save" }) as HTMLButtonElement).disabled).toBe(false));
    save(sheet);
    await closed();
    expect(calls.map(([method]) => method)).toEqual(["PATCH", "PUT", "PUT"]);
  });

  it("shows the backend's words for a taken name and sends no times", async () => {
    const { calls } = setup({ fail: (path) => path.startsWith("/household/places/") ? new ApiError(409, "shared place already exists") : undefined });
    const sheet = await open();
    rename(sheet, "Pool");
    fireEvent.click(chip(sheet, "5"));
    save(sheet);
    await waitFor(() => expect(sheet.getByRole("alert").textContent).toBe("Name: shared place already exists"));
    expect(calls).toHaveLength(1);
  });

  it.each(["0", "601", "2.5"])("sends nothing while Other holds %s", async (value) => {
    const { calls } = setup();
    const sheet = await open();
    rename(sheet, "Dance studio");
    fireEvent.click(chip(sheet, "Other"));
    fireEvent.change(sheet.getByLabelText("Minutes to Pool"), { target: { value } });
    save(sheet);
    expect((await sheet.findByRole("alert")).textContent).toBe("Use a whole number from 1 to 600 minutes");
    expect(calls).toEqual([]);
  });

  it("keeps the Other value when another row is opened, and sends it", async () => {
    const { calls } = setup();
    const sheet = await open();
    fireEvent.click(chip(sheet, "Other"));
    fireEvent.change(sheet.getByLabelText("Minutes to Pool"), { target: { value: "52" } });
    fireEvent.click(row(sheet, "Lab"));
    expect(row(sheet, "Pool").textContent).toBe("Pool52 min");
    fireEvent.click(row(sheet, "Pool"));
    expect((sheet.getByLabelText("Minutes to Pool") as HTMLInputElement).value).toBe("52");
    save(sheet);
    await closed();
    expect(calls).toEqual([["PUT", "/household/travel", { from_id: "pool", to_id: "studio", minutes: 52 }]]);
  });

  it("lets an owner who is not the admin rename but only read the times", async () => {
    const { calls } = setup({ admin: false, owner: "priya" });
    const sheet = await open();
    expect(sheet.getByText("Your place")).toBeTruthy();
    expect(sheet.queryByRole("button", { name: /^Flat/ })).toBeNull();
    expect(sheet.queryByRole("button", { name: "20" })).toBeNull();
    expect(sheet.getByText("15 min")).toBeTruthy();
    rename(sheet, "Dance studio");
    save(sheet);
    await closed();
    expect(calls.map(([method]) => method)).toEqual(["PATCH"]);
  });

  it("shows the name as text, and no Save, to someone who may change nothing", async () => {
    setup({ admin: false, owner: "kofi" });
    const sheet = await open();
    expect(sheet.getByText("Kofi’s place")).toBeTruthy();
    expect(sheet.queryByLabelText("Name")).toBeNull();
    expect(sheet.queryByRole("button", { name: "Save" })).toBeNull();
  });
});

describe("R1 the place sheet", () => {
  // The API gives each pair once, with from_id < to_id ("flat" sorts before "studio").
  it("finds a time stored the other way round, on the place with the lowest id", async () => {
    setup();
    const sheet = await open("Flat");
    expect(row(sheet, "Studio").textContent).toBe("Studio15 min");
  });

  it("offers the eight minute chips of the picture", async () => {
    setup();
    const sheet = await open();
    const chips = sheet.getAllByRole("button").map((b) => b.textContent).filter((text) => /^\d+$/.test(text ?? ""));
    expect(chips).toEqual(["5", "10", "15", "20", "25", "30", "45", "60"]);
  });

  it("does not quietly drop an emptied time", async () => {
    const { calls } = setup();
    const sheet = await open();
    fireEvent.click(row(sheet, "Flat"));
    fireEvent.click(chip(sheet, "Other"));
    fireEvent.change(sheet.getByLabelText("Minutes to Flat"), { target: { value: "" } });
    save(sheet);
    expect((await sheet.findByRole("alert")).textContent).toBe("Use a whole number from 1 to 600 minutes");
    expect(calls).toEqual([]);
  });

  it("opens the add sheet without an old error", async () => {
    setup({ fail: (path) => path === "/household/places" ? new ApiError(409, "that name is taken") : undefined });
    fireEvent.click(await screen.findByRole("button", { name: "Somewhere else" }));
    let sheet = within(await screen.findByRole("dialog"));
    fireEvent.change(sheet.getByLabelText("Name"), { target: { value: "Gym" } });
    fireEvent.click(sheet.getByRole("button", { name: "Add Gym" }));
    await sheet.findByText("that name is taken");
    fireEvent.click(sheet.getByRole("button", { name: "Close" }));
    await closed();
    fireEvent.click(screen.getByRole("button", { name: "Somewhere else" }));
    sheet = within(await screen.findByRole("dialog"));
    expect(sheet.queryByText("that name is taken")).toBeNull();
  });

  it("counts one place in the singular", async () => {
    setup({ without: [{ id: "lab", name: "Lab" }] });
    expect(await screen.findByText("1 place has no travel times yet. You can add them later.")).toBeTruthy();
  });
});

describe("S86 where Places was opened from", () => {
  it.each([
    ["family", "/app/family"],
    ["my-calendar", "/app/my-calendar"],
    ["settings", "/app/settings"],
  ])("from %s: no step count, Back and Done return there", async (from, origin) => {
    for (const name of ["Back", "Done"]) {
      window.history.replaceState(null, "", `/app/places?from=${from}`);
      setup();
      await screen.findByRole("button", { name: /^Studio/ });
      expect(screen.queryByText("2 of 3")).toBeNull();
      expect(screen.queryByRole("button", { name: "Continue" })).toBeNull();
      fireEvent.click(screen.getByRole("button", { name }));
      expect(location.pathname).toBe(origin);
      cleanup();
    }
  });

  it.each(["", "?from=https://evil.example", "?from=/app/family"])("first run%s keeps its steps", async (search) => {
    for (const [name, to] of [["Back", "/app/start"], ["Continue", "/app/invites"]]) {
      window.history.replaceState(null, "", `/app/places${search}`);
      setup();
      await screen.findByRole("button", { name: /^Studio/ });
      expect(screen.getByText("2 of 3")).toBeTruthy();
      fireEvent.click(screen.getByRole("button", { name }));
      expect(location.pathname).toBe(to);
      cleanup();
    }
  });
});
