import { StrictMode, useState } from "react";
import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { Notes } from "./Notes";
import { Understood } from "./Understood";
import { AddPerson } from "./StartFamily";
import { Sheet } from "./Sheet";
import { ApiError, createApi, type Api } from "./api";
import { usePeoplePlaces } from "./usePeoplePlaces";

afterEach(() => { cleanup(); vi.restoreAllMocks(); });

function client() {
  return {
    token: () => "token", session: () => ({ token: true, person_id: "priya", admin: false }),
    get: vi.fn(async (path: string) => {
      if (path === "/me") return { person_id: "priya", name: "Priya", admin: false };
      if (path === "/household/checklist") return { people: [], places_without_travel: [] };
      if (path === "/household/places") return { places: [], travel: [] };
      if (path === "/household/places/suggestions") return { suggestions: [] };
      if (path === "/me/notes") return { notes: [] };
      if (path === "/me/commitments") return { commitments: [{ id: "priya-event", title: "Violin practice", start: "2026-12-15T09:00:00+05:30", end: "2026-12-15T10:00:00+05:30", source: "ics" }] };
      if (path === "/builder/pending") return { priya: [{ id: "p0", kind: "REQUIRES", from_id: "priya-event", reason: "Priya needs a ride", props: {} }, { id: "p1", kind: "flexibility", from_id: "priya-event", reason: "Ordinary event", props: { flexibility: "fixed" } }] };
      throw new Error(path);
    }),
    post: vi.fn(async (_path: string, body: unknown) => body),
    put: vi.fn(async () => ({})),
  } as unknown as Api;
}

describe("onboarding screen behavior", () => {
  it("keeps custom household names in understanding and only confirms selected guesses/flexibility", async () => {
    const api = client();
    render(<Understood client={api} />);
    await screen.findByText("Violin practice");
    expect(screen.getByText("Tue 15 Dec, 09:00 to 10:00")).toBeTruthy();
    for (const name of ["Sarah", "William", "Ellie", "Emma", "Sophie"]) expect(screen.queryByText(new RegExp(name))).toBeNull();
    fireEvent.click(screen.getByRole("button", { name: "Yes" }));
    fireEvent.click(screen.getByRole("button", { name: "Can skip" }));
    fireEvent.click(screen.getByRole("button", { name: "Looks right" }));
    await waitFor(() => expect(api.post).toHaveBeenCalledWith("/builder/confirm", { person_id: "priya", proposal_ids: ["p0"], flexibility: { "priya-event": "droppable" } }));
  });

  it("does not confirm when every guess/chip is left unselected and deduplicates StrictMode propose", async () => {
    const api = client();
    render(<StrictMode><Understood client={api} /></StrictMode>);
    await screen.findByText("Violin practice");
    expect(vi.mocked(api.post).mock.calls.filter(([path]) => path.startsWith("/builder/propose/"))).toHaveLength(1);
    fireEvent.click(screen.getByRole("button", { name: "Looks right" }));
    await waitFor(() => expect(location.pathname).toBe("/app/notes"));
    expect(vi.mocked(api.post).mock.calls.filter(([path]) => path === "/builder/confirm")).toHaveLength(0);
  });

  it("posts notes with the specified chip and typed classification without duplicates", async () => {
    const api = client();
    vi.mocked(api.post).mockImplementation(async (_path, body) => ({ ...(body as object), id: crypto.randomUUID() }) as never);
    render(<Notes client={api} />);
    await screen.findByLabelText(/Add a note/);
    await waitFor(() => expect(api.get).toHaveBeenCalledWith("/me/notes"));
    for (const [text, kind] of [["Max 1 extra pickup a week", "limit"], ["No plans on Sundays", "limit"], ["I need 30 min after appointments", "preference"]]) {
      fireEvent.click(screen.getByRole("button", { name: text }));
      await waitFor(() => expect(api.post).toHaveBeenCalledWith("/me/notes", { kind, text }));
      await waitFor(() => expect((screen.getByRole("button", { name: text }) as HTMLButtonElement).disabled).toBe(true));
    }
    for (const [text, kind] of [["Quiet after 9", "limit"], ["Mornings are easier", "preference"]]) {
      fireEvent.change(screen.getByLabelText(/Add a note/), { target: { value: text } });
      fireEvent.click(screen.getByRole("button", { name: "Add" }));
      await waitFor(() => expect(api.post).toHaveBeenCalledWith("/me/notes", { kind, text }));
    }
  });

  it("sends children with carers and no has_agent, and adults with a phone by default", async () => {
    const save = vi.fn(async (_spec: unknown) => true);
    render(<AddPerson adults={[{ id: "priya", name: "Priya" }]} onSave={save} onClose={() => undefined} />);
    fireEvent.change(screen.getByLabelText("Name"), { target: { value: "Rohan" } });
    fireEvent.click(screen.getByRole("button", { name: "Child" }));
    fireEvent.click(screen.getByRole("button", { name: "Priya" }));
    fireEvent.click(screen.getByRole("button", { name: "Add Rohan" }));
    await waitFor(() => expect(save).toHaveBeenCalledWith({ name: "Rohan", role: "Child", is_dependent: true, cared_for_by: ["priya"] }));
    expect(save.mock.calls[0][0]).not.toHaveProperty("has_agent");
    cleanup();
    render(<AddPerson onSave={save} onClose={() => undefined} />);
    fireEvent.change(screen.getByLabelText("Name"), { target: { value: "Nikhil" } });
    fireEvent.click(screen.getByRole("button", { name: "Add Nikhil" }));
    await waitFor(() => expect(save).toHaveBeenCalledWith({ name: "Nikhil", role: "Partner", can_drive: false, has_agent: true }));
  });

  it("closes the sheet on Escape and returns focus to its opener", async () => {
    function Demo() { const [open, setOpen] = useState(false); return <><button onClick={() => setOpen(true)}>Open sheet</button>{open && <Sheet title="A real sheet" onClose={() => setOpen(false)}><button>Inside</button></Sheet>}</>; }
    render(<Demo />);
    const opener = screen.getByRole("button", { name: "Open sheet" }); opener.focus(); fireEvent.click(opener);
    await screen.findByRole("dialog");
    fireEvent.keyDown(document.activeElement ?? document.body, { key: "Escape" });
    await waitFor(() => expect(screen.queryByRole("dialog")).toBeNull());
    await waitFor(() => expect(document.activeElement).toBe(opener));
  });

  it("reports the travel range locally instead of a false network error", async () => {
    const api = client();
    function Travel() { const state = usePeoplePlaces(api); return <><button onClick={() => void state.travel("home", "studio", 0)}>Invalid travel</button><span>{state.errors["travel:home:studio"]}</span></>; }
    render(<Travel />);
    fireEvent.click(screen.getByRole("button", { name: "Invalid travel" }));
    expect(await screen.findByText("Use a whole number from 1 to 600 minutes")).toBeTruthy();
    expect(api.put).not.toHaveBeenCalled();
  });

  it("re-enables unauthorized handling when setup or guest establishes a new session", async () => {
    const unauthorized = vi.fn();
    const fetcher = vi.fn<typeof fetch>().mockResolvedValue(new Response(JSON.stringify({ detail: "unauthenticated" }), { status: 401 }));
    const api = createApi({ storage: null, fetch: fetcher, onUnauthorized: unauthorized });
    await expect(api.get("/me")).rejects.toBeInstanceOf(ApiError);
    api.acceptSession({ token: "new-token", person_id: "priya", admin: true });
    fetcher.mockResolvedValueOnce(new Response(JSON.stringify({ detail: "unauthenticated" }), { status: 401 }));
    await expect(api.get("/me")).rejects.toBeInstanceOf(ApiError);
    expect(unauthorized).toHaveBeenCalledTimes(2);
  });
});
