import { act, cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { ApiError, type Api } from "./api";
import { Composer } from "./Composer";
import { Notes } from "./Notes";
import { GraphPane } from "./GraphPane";
import { settingsGroups, type useSettings } from "./useSettings";
import { peek, store } from "./screenCache";

afterEach(() => { cleanup(); vi.restoreAllMocks(); window.history.replaceState(null, "", "/"); });

const IDEA = "Max 1 extra pickup a week";
type Note = { id: string; kind: string; text: string };

function client(notes: Note[] = [{ id: "n1", kind: "limit", text: IDEA }, { id: "n2", kind: "preference", text: "Mornings are easier" }]) {
  let count = 0;
  return {
    token: () => "token",
    get: vi.fn(async () => ({ notes })),
    post: vi.fn(async (_path: string, body: object) => ({ ...body, id: `new${++count}` })),
    remove: vi.fn(async () => undefined),
  } as unknown as Api;
}
const button = (name: string | RegExp) => screen.getByRole("button", { name }) as HTMLButtonElement;
const listed = () => screen.queryAllByRole("listitem").map((item) => item.querySelector("span span")?.textContent);
const press = async (name: string) => { await act(async () => { fireEvent.click(button(name)); }); };

describe("removing a private note", () => {
  it("removes at once, says so, and Undo adds the same kind and text back", async () => {
    const api = client();
    store(api, "settings", { notes: 2 });
    render(<Notes client={api} />);
    await screen.findByText("Mornings are easier");
    await press("Remove Mornings are easier");
    expect(api.remove).toHaveBeenCalledWith("/me/notes/n2");
    expect(listed()).toEqual([IDEA]);
    expect(screen.getByRole("status").textContent).toBe("Removed.");
    await waitFor(() => expect(document.activeElement).toBe(button("Undo")));
    expect(peek<{ notes: Note[] }>(api, "notes")?.notes.map((n) => n.id)).toEqual(["n1"]);
    expect(peek(api, "settings")).toBeUndefined();
    await press("Undo");
    expect(api.post).toHaveBeenCalledWith("/me/notes", { kind: "preference", text: "Mornings are easier" });
    expect(listed()).toEqual([IDEA, "Mornings are easier"]);
    expect(screen.queryByRole("status")).toBeNull();
    expect(screen.queryByRole("button", { name: "Undo" })).toBeNull();
  });

  it("the line goes when another note is added or removed", async () => {
    render(<Notes client={client()} />);
    await screen.findByText("Mornings are easier");
    await press("Remove Mornings are easier");
    fireEvent.change(screen.getByLabelText(/Add a note/), { target: { value: "Quiet after 9" } });
    await press("Add");
    expect(screen.queryByText("Removed.")).toBeNull();
    await press("Remove Quiet after 9");
    await press(`Remove ${IDEA}`);
    expect(screen.getAllByRole("button", { name: "Undo" })).toHaveLength(1);
    await press("Undo");
    expect(listed()).toEqual([IDEA]);
  });

  it("a failed Add leaves the focus where it was, not on Undo", async () => {
    const api = client();
    render(<Notes client={api} />);
    await screen.findByText("Mornings are easier");
    await press("Remove Mornings are easier");
    vi.mocked(api.post).mockRejectedValue(new ApiError(500, "Server down"));
    const field = screen.getByLabelText(/Add a note/);
    fireEvent.change(field, { target: { value: "Quiet after 9" } });
    field.focus();
    await press("Add");
    expect(screen.getByRole("alert").textContent).toBe("Server down");
    expect(document.activeElement).toBe(field);
  });

  it("after Undo the focus goes to the note field", async () => {
    render(<Notes client={client()} />);
    await screen.findByText("Mornings are easier");
    await press("Remove Mornings are easier");
    await press("Undo");
    expect(document.activeElement).toBe(screen.getByLabelText(/Add a note/));
  });

  it("a note already gone drops its line, with no Undo and no error", async () => {
    const api = client();
    vi.mocked(api.remove).mockRejectedValue(new ApiError(404, "note not found"));
    render(<Notes client={api} />);
    await screen.findByText("Mornings are easier");
    await press("Remove Mornings are easier");
    expect(listed()).toEqual([IDEA]);
    expect(screen.queryByRole("button", { name: "Undo" })).toBeNull();
    expect(screen.queryByRole("alert")).toBeNull();
  });

  it("two notes with the same words are two lines", async () => {
    const errors = vi.spyOn(console, "error").mockImplementation(() => undefined);
    render(<Notes client={client([{ id: "a", kind: "limit", text: IDEA }, { id: "b", kind: "limit", text: IDEA }])} />);
    await screen.findAllByText(IDEA);
    expect(errors.mock.calls.filter((call) => String(call[0]).includes("same key"))).toEqual([]);
  });

  it("keeps the note and says why when it fails; one request at a time", async () => {
    const api = client();
    let fail: (reason: unknown) => void = () => undefined;
    vi.mocked(api.remove).mockImplementation(() => new Promise((_resolve, reject) => { fail = reject; }));
    render(<Notes client={api} />);
    await screen.findByText("Mornings are easier");
    await press("Remove Mornings are easier");
    expect(button(`Remove ${IDEA}`).disabled).toBe(true);
    await act(async () => { fail(new ApiError(500, "Server down")); });
    expect(screen.getByRole("alert").textContent).toBe("Can’t remove this right now.");
    expect(listed()).toEqual([IDEA, "Mornings are easier"]);
    expect(button(`Remove ${IDEA}`).disabled).toBe(false);
    expect(screen.queryByText("Removed.")).toBeNull();
  });

  it("a removed idea chip can be used again", async () => {
    const api = client([]);
    render(<Notes client={api} />);
    await screen.findByLabelText(/Add a note/);
    await press(IDEA);
    expect(button(IDEA).disabled).toBe(true);
    await press(`Remove ${IDEA}`);
    expect(button(IDEA).disabled).toBe(false);
    await press(IDEA);
    expect(vi.mocked(api.post).mock.calls).toHaveLength(2);
    expect(listed()).toEqual([IDEA]);
  });
});

describe("notes opened from Settings", () => {
  it("returns to Settings, says Done and hides the step count", async () => {
    for (const name of ["Back", "Done"]) {
      window.history.replaceState(null, "", "/app/notes?from=settings");
      render(<Notes client={client()} />);
      await screen.findByLabelText(/Add a note/);
      expect(screen.queryByText("3 of 3")).toBeNull();
      expect(screen.queryByRole("button", { name: "Finish" })).toBeNull();
      fireEvent.click(button(name));
      expect(window.location.pathname).toBe("/app/settings");
      cleanup();
    }
  });

  it("the first-run path stays as it was", async () => {
    for (const [name, to] of [["Back", "/app/understood"], ["Finish", "/app"]]) {
      window.history.replaceState(null, "", "/app/notes");
      render(<Notes client={client()} />);
      await screen.findByLabelText(/Add a note/);
      expect(screen.getByText("3 of 3")).toBeTruthy();
      fireEvent.click(button(name));
      expect(window.location.pathname).toBe(to);
      cleanup();
    }
  });

  it("Settings opens Private notes with its origin", () => {
    const view = { data: { me: { name: "Priya", admin: false }, role: null, link: { connected: false }, notes: 1, google: { configured: false, connected: false }, devices: [] }, errors: {}, flash: {}, pending: {}, uncopied: {} } as unknown as ReturnType<typeof useSettings>;
    const row = settingsGroups(view).flatMap((group) => group.rows).find((entry) => entry.label === "Private notes")!;
    row.onClick!();
    expect(window.location.pathname + window.location.search).toBe("/app/notes?from=settings");
  });
});

describe("a half-finished running late message", () => {
  const nudge = "Add the new time, like 18:15, or send it as it is.";
  function composer() {
    const send = vi.fn(async () => undefined);
    render(<Composer send={send} pending={false} offline={false} chips={[]} />);
    const box = screen.getByLabelText("Message the family") as HTMLTextAreaElement;
    const type = (value: string) => fireEvent.change(box, { target: { value } });
    return { send, box, type };
  }

  it.each(["I’m running late, till ", "running until...", "Running TILL . ", "stuck till…"])("keeps %j unsent, by Enter and by the button", (value) => {
    const { send, box, type } = composer();
    const region = screen.getByRole("status");
    type(value);
    expect(region.textContent).toBe("");
    fireEvent.keyDown(box, { key: "Enter" });
    expect(screen.getByRole("status")).toBe(region);
    expect(region.textContent).toBe(nudge);
    // A key held down is not a second Send.
    fireEvent.keyDown(box, { key: "Enter", repeat: true });
    expect(send).not.toHaveBeenCalled();
    expect(box.value).toBe(value);
    expect(document.activeElement).toBe(box);
  });

  it.each(["till 18:15", "I will stay still", "Until tomorrow then"])("sends %j", (value) => {
    const { send, box, type } = composer();
    type(value);
    fireEvent.keyDown(box, { key: "Enter" });
    expect(send).toHaveBeenCalledWith(value);
    expect(screen.getByRole("status").textContent).toBe("");
  });

  it.each(["Enter", "Send"])("sends it as it is on a second %s with the same words", (how) => {
    const { send, box, type } = composer();
    const go = () => (how === "Enter" ? fireEvent.keyDown(box, { key: "Enter" }) : fireEvent.click(button("Send")));
    type("I left my card at the till");
    (how === "Enter" ? box : button("Send")).focus();
    go();
    expect(send).not.toHaveBeenCalled();
    expect(box.value).toBe("I left my card at the till");
    expect(document.activeElement).toBe(box);
    go();
    expect(send).toHaveBeenCalledWith("I left my card at the till");
    expect(box.value).toBe("");
    expect(screen.getByRole("status").textContent).toBe("");
  });

  it("the line goes as soon as the text changes, and the finished message sends", () => {
    const { send, box, type } = composer();
    type("I’m running late, till ");
    fireEvent.keyDown(box, { key: "Enter" });
    type("I’m running late, till 1");
    expect(screen.queryByText(nudge)).toBeNull();
    type("I’m running late, till ");
    expect(screen.queryByText(nudge)).toBeNull();
    type("I’m running late, till 18:15");
    fireEvent.keyDown(box, { key: "Enter" });
    expect(send).toHaveBeenCalledWith("I’m running late, till 18:15");
  });
});

describe("R1 the empty graph pane", () => {
  it("says how to report a change: start with @wegotchu", () => {
    render(<GraphPane graph={null} detail={null} />);
    expect(screen.getByText("No fixes yet. Start with @wegotchu to tell us what changed.")).toBeTruthy();
  });
});

describe("the laptop side panel", () => {
  it.each([["running", "No plans tried yet."], ["done", "This fix tried no plans."]])("says the right thing for a %s run with no plans", (status, words) => {
    render(<GraphPane graph={null} detail={{ run_id: "r1", status, plans: [] }} />);
    expect(screen.getByText(words)).toBeTruthy();
  });
});
