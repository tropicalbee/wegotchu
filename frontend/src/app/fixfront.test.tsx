import { useState } from "react";
import { act, cleanup, fireEvent, render, renderHook, screen, waitFor, within } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import App from "../App";
import api, { ApiError, type Api } from "./api";
import { SignedOut } from "./Access";
import { Calendar } from "./Calendar";
import { Composer } from "./Composer";
import { describeFix, Fixes } from "./Fixes";
import { Invites } from "./Invites";
import { Join } from "./Join";
import { nextStep, type Checklist } from "./onboarding";
import { cardFace } from "./planFace";
import { DeclineSheet } from "./PlanSheets";
import { Sheet } from "./Sheet";
import { StartFamily } from "./StartFamily";
import { Thread } from "./Thread";
import type { Card, RunItem } from "./threadModel";
import { useThread } from "./useThread";

// The shared client keeps the fetch it saw at import, so hand it one a test can swap.
const net = vi.hoisted(() => {
  const box = { reply: async (): Promise<Response> => new Response(JSON.stringify({ state: "empty" })) };
  globalThis.fetch = () => box.reply();
  return box;
});

afterEach(async () => {
  cleanup();
  // A closed sheet steps back a moment later; let that finish before the next test.
  await new Promise((resolve) => setTimeout(resolve, 20));
  vi.restoreAllMocks(); vi.unstubAllGlobals();
  window.localStorage.clear(); window.sessionStorage.clear();
  window.history.replaceState(null, "", "/");
});

const run: RunItem = { kind: "run", run_id: "r1", reporter_id: "priya", reporter_name: "Priya", text: "I am late", ts: "2026-12-15T09:00:00+05:30", status: "done", summary: "Practice mode.", plan_ids: [] };
function fake(routes: Record<string, unknown> = {}, signedIn = true) {
  const all: Record<string, unknown> = {
    "/me": { person_id: "priya", name: "Priya", admin: false },
    "/thread": { items: [], next_before: null },
    "/ledger": { people: [{ person_id: "priya", name: "Priya", covered: 0, total: 0 }], day: "2026-12-15" },
    "/me/inbox": { items: [], running_run_id: null },
    "/setup/status": { state: "empty" },
    ...routes,
  };
  return {
    token: () => signedIn ? "t" : null,
    session: () => ({ token: signedIn, person_id: signedIn ? "priya" : null, admin: false }),
    get: vi.fn(async (path: string) => { if (path in all) return all[path]; if (path.startsWith("/runs/")) return { messages: [], plans: [] }; throw new ApiError(404, path); }),
    post: vi.fn(async (_path: string, _body?: unknown) => ({} as unknown)),
    join: vi.fn(async () => ({ token: "n", person_id: "nikhil", admin: false })),
    upload: vi.fn(async () => ({ imported: 0, updated: 0, removed: 0, unknown_locations: [] })),
    stream: vi.fn(async () => undefined),
    onSessionChange: () => () => undefined,
  };
}
const as = (client: ReturnType<typeof fake>) => client as unknown as Api;

describe("faults a family hit", () => {
  it("1: a new family can be created, with your name and Continue with 1 person", async () => {
    render(<StartFamily client={as(fake({}, false))} />);
    fireEvent.change(screen.getByLabelText("Family name"), { target: { value: "Rao" } });
    fireEvent.change(screen.getByLabelText("Your name"), { target: { value: "Priya" } });
    expect(screen.getByText("You")).toBeTruthy();
    const go = screen.getByRole("button", { name: "Continue with 1 person" }) as HTMLButtonElement;
    expect(go.disabled).toBe(false);
  });

  it("2: a setup link opens the family form and the code survives a reload", async () => {
    window.history.replaceState(null, "", "/app/setup#setup=abc123");
    render(<App />);
    expect(await screen.findByText("Who’s in your family?")).toBeTruthy();
    expect(window.sessionStorage.getItem("wegotchu.setup")).toBe("abc123");
  });

  it("3: places and understanding left alone do not trap anyone", () => {
    const list: Checklist = { places_count: 2, places_without_travel: [{ id: "x", name: "X" }], people: [
      { person_id: "priya", name: "Priya", has_agent: true, is_dependent: false, joined: true, has_calendar: true, builder_confirmed: false },
      { person_id: "n", name: "N", has_agent: false, is_dependent: false, joined: null, has_calendar: false, builder_confirmed: false },
    ] };
    const session = { token: true, person_id: "priya", admin: true, places_visited: true, understood_seen: true };
    expect(nextStep(session, { state: "ready" }, list)).toBe("/app/notes");
  });

  it("4: an invite link never switches a signed-in device silently", async () => {
    const client = fake();
    window.history.replaceState(null, "", "/app/join#code=abc");
    render(<Join client={as(client)} />);
    expect(await screen.findByText("You’re signed in as Priya on this device.")).toBeTruthy();
    expect(client.join).not.toHaveBeenCalled();
    fireEvent.click(screen.getByRole("button", { name: "Stay signed in as Priya" }));
    expect(window.location.pathname).toBe("/app");
    expect(client.join).not.toHaveBeenCalled();
  });

  it("5: signed out offers the recovery code, and the field opens directly", () => {
    render(<SignedOut client={as(fake())} />);
    fireEvent.click(screen.getByRole("button", { name: "I have a recovery code" }));
    cleanup();
    render(<Join client={as(fake({}, false))} />);
    expect(screen.getByLabelText("Recovery code")).toBeTruthy();
  });

  it("6: a lost reply is retried with the same id, and a 409 offers no Retry", async () => {
    const client = fake();
    client.post.mockRejectedValueOnce(new TypeError("lost")).mockRejectedValueOnce(new TypeError("lost")).mockResolvedValue({ kind: "answer", text: "ok" });
    const { result } = renderHook(() => useThread(as(client)));
    await waitFor(() => expect(result.current.state.status).toBe("ready"));
    for (let i = 0; i < 4; i++) await act(async () => { await result.current.send("late"); });
    const sent = client.post.mock.calls.map((call) => (call[1] as { client_id: string }).client_id);
    expect(sent[0]).toMatch(/^[A-Za-z0-9-]{8,64}$/);
    expect(sent[1]).toBe(sent[0]);
    expect(sent[2]).toBe(sent[0]);
    expect(sent[3]).not.toBe(sent[0]);
    client.post.mockRejectedValue(new ApiError(409, "This plan was cancelled."));
    await act(async () => { await result.current.approve("p1"); });
    expect(result.current.error).toBe("This plan was cancelled.");
    expect(result.current.conflict).toBe(true);
    expect(result.current.failed.p1).toBeFalsy();
  });

  it("6b: a lost reply to a message that called wegotchu still clears the box", async () => {
    const client = fake();
    let landed = false;
    const plain = client.get.getMockImplementation()!;
    client.get.mockImplementation(async (path: string) => path === "/thread" && landed ? { items: [{ ...run, text: "stuck at work", status: "running" }], next_before: null } : plain(path));
    client.post.mockImplementation(async () => { landed = true; throw new TypeError("lost"); });
    const { result } = renderHook(() => useThread(as(client)));
    await waitFor(() => expect(result.current.state.status).toBe("ready"));
    let sent: boolean | undefined;
    await act(async () => { sent = await result.current.send("@Wegotchu, stuck at work"); });
    expect(sent).toBe(true);
  });

  async function slowSend(text: string, client = fake()) {
    let answer!: (reply: unknown) => void;
    let fail!: (reason: unknown) => void;
    client.post.mockImplementationOnce(() => new Promise((resolve, reject) => { answer = resolve; fail = reject; }));
    render(<Thread client={as(client)} />);
    await waitFor(() => expect(screen.queryByLabelText("Loading family thread")).toBeNull());
    const box = screen.getByLabelText("Message the family") as HTMLTextAreaElement;
    fireEvent.change(box, { target: { value: text } });
    fireEvent.click(screen.getByRole("button", { name: "Send" }));
    expect(screen.getByText(text, { selector: "p" })).toBeTruthy();
    const serve = (items: unknown[]) => client.get.mockImplementation(async (path: string) => path === "/thread" ? { items, next_before: null } : path === "/me" ? { person_id: "priya", name: "Priya" } : path === "/ledger" ? { people: [] } : { messages: [], plans: [], items: [] });
    return { box, serve, answer: (reply: unknown) => act(async () => { answer(reply); }), fail: () => act(async () => { fail(new TypeError("lost")); }) };
  }
  const typing = () => screen.queryByLabelText("wegotchu is finding a fix");
  const said = (text: string) => screen.queryAllByText(text, { selector: "p" });
  const message = { kind: "message", id: "m1", person_id: "priya", name: "Priya", text: "hello all", ts: "2026-12-15T09:00:00+05:30" };

  it("15a: the words show at once and are not doubled by the message reply", async () => {
    const send = await slowSend("hello all");
    expect(typing()).toBeNull();
    send.serve([message]);
    await send.answer({ kind: "message", message });
    expect(said("hello all")).toHaveLength(1);
  });

  it("15b: a call shows wegotchu typing until the run is in the thread", async () => {
    const send = await slowSend("@wegotchu stuck at work");
    expect(typing()).toBeTruthy();
    send.serve([{ ...run, run_id: "r9", text: "stuck at work" }]);
    await send.answer({ kind: "change", run_id: "r9" });
    expect(said("@wegotchu stuck at work")).toHaveLength(0);
    expect(said("stuck at work")).toHaveLength(1);
    expect(typing()).toBeNull();
  });

  it("15c: an answer replaces the waiting words", async () => {
    const send = await slowSend("@wegotchu who has pickup");
    await send.answer({ kind: "answer", text: "Priya does." });
    expect(said("@wegotchu who has pickup")).toHaveLength(1);
    expect(screen.getByText("Priya does.")).toBeTruthy();
    expect(typing()).toBeNull();
  });

  it("15d: a failed send takes them away and gives the box its words back", async () => {
    const send = await slowSend("@wegotchu help");
    await send.fail();
    await waitFor(() => expect(send.box.value).toBe("@wegotchu help"));
    expect(said("@wegotchu help").filter((node) => node !== (send.box as Element))).toHaveLength(0);
    expect(typing()).toBeNull();
  });

  it("7: a choice sends the words again with the plan, then the chips go", async () => {
    const client = fake();
    client.post.mockResolvedValue({ kind: "run", run_id: "r2" }).mockResolvedValueOnce({ kind: "answer", text: "Which plan changed?", choices: [{ id: "c1", title: "Sophie school pickup" }] });
    render(<Thread client={as(client)} />);
    fireEvent.change(screen.getByLabelText("Message the family"), { target: { value: "can't today" } });
    await waitFor(() => expect(screen.queryByLabelText("Loading family thread")).toBeNull());
    fireEvent.click(screen.getByRole("button", { name: "Send" }));
    fireEvent.click(await screen.findByRole("button", { name: "Sophie school pickup" }));
    await waitFor(() => expect(client.post).toHaveBeenLastCalledWith("/chat", expect.objectContaining({ text: "can't today", about: "c1", find_fix: true })));
    expect(screen.queryByRole("button", { name: "Sophie school pickup" })).toBeNull();
  });

  it("sends back what the sender says happened, and says once that there was a second thing", async () => {
    const client = fake();
    client.post.mockResolvedValue({ kind: "change", run_id: "r2", more: true }).mockResolvedValueOnce({ kind: "answer", text: "Is Gym cancelled, or does someone else need to do it?", choices: [{ id: "c1", title: "It’s cancelled", change: "cancel" }, { id: "c1", title: "Someone else needs to do it", change: "cover" }] });
    render(<Thread client={as(client)} />);
    fireEvent.change(screen.getByLabelText("Message the family"), { target: { value: "gym is a no" } });
    await waitFor(() => expect(screen.queryByLabelText("Loading family thread")).toBeNull());
    fireEvent.click(screen.getByRole("button", { name: "Send" }));
    fireEvent.click(await screen.findByRole("button", { name: "Someone else needs to do it" }));
    await waitFor(() => expect(client.post).toHaveBeenLastCalledWith("/chat", expect.objectContaining({ text: "gym is a no", about: "c1", change: "cover" })));
    expect(await screen.findAllByText("You mentioned something else too. Send it as its own message, so nothing gets lost.")).toHaveLength(1);
  });

  it("8: an outdated plan asks nothing and waits on no one; a practice run says nothing extra", async () => {
    const card = { plan_id: "p", run_id: "r1", title: "T", summary: "S", mine: null, others: [], approvals: [], decide_for: [], can_approve: true, my_decision: null, outdated: true, state: "open" } as unknown as Card;
    const face = cardFace(card, "priya");
    expect(face.status).toBe("The calendars changed, so this plan no longer fits.");
    expect(face.action.kind).toBe("none");
    const detail = { run_id: "r1", plans: [{ plan_id: "p", valid: true, applied: false, rejected_for: null, changes: [], chosen: true }] };
    expect(describeFix(run, detail as never, card, null).status).toBe("open");
    render(<Thread client={as(fake({ "/thread": { items: [{ ...run, practice: true }], next_before: null } }))} />);
    await screen.findByText("Practice mode.");
    expect(screen.queryByText("Ask someone directly, or change the plan by hand.")).toBeNull();
  });

  it("8b: a change that breaks nothing asks for nothing and is not open trouble", async () => {
    const clear = { ...run, clear: true, summary: "Nothing else is affected." };
    expect(describeFix(clear, null, null, null).outcome).toBe("");
    const client = fake({ "/thread": { items: [clear], next_before: null }, "/household/graph": { nodes: [], edges: [] } });
    render(<Thread client={as(client)} />);
    await screen.findByText("Nothing else is affected.");
    expect(screen.queryByText("Ask someone directly, or change the plan by hand.")).toBeNull();
    cleanup();
    render(<Fixes client={as(client)} />);
    await screen.findByText("Nothing is waiting on an answer.");
    expect(screen.queryByRole("link", { name: /I am late/ })).toBeNull();
  });

  it("9: the offline line, and Send works again once online", async () => {
    render(<Thread client={as(fake())} />);
    fireEvent.change(screen.getByLabelText("Message the family"), { target: { value: "hi" } });
    act(() => { window.dispatchEvent(new Event("offline")); });
    expect(screen.getByText("You’re offline. Your message stays here until you’re back.")).toBeTruthy();
    act(() => { window.dispatchEvent(new Event("online")); });
    await waitFor(() => expect((screen.getByRole("button", { name: "Send" }) as HTMLButtonElement).disabled).toBe(false));
  });

  function Screen({ save }: { save?: boolean }) {
    const [on, setOn] = useState(true);
    return on ? <Sheet title="S" onClose={() => setOn(false)}>
      <button type="button" onClick={() => setOn(false)}>Shut</button>
      {save && <button type="button" onClick={() => { window.history.pushState(null, "", "/app/next"); setOn(false); }}>Save</button>}
    </Sheet> : <p>closed</p>;
  }
  const settle = () => act(async () => { await new Promise((resolve) => setTimeout(resolve, 20)); });

  it("10a: Back closes the sheet and stays on the screen", async () => {
    window.history.replaceState(null, "", "/app/here");
    render(<Screen />);
    await act(async () => { window.history.back(); });
    expect(await screen.findByText("closed")).toBeTruthy();
    expect(window.location.pathname).toBe("/app/here");
  });

  it("10b: closing by button takes its history entry back", async () => {
    render(<Screen />);
    expect(window.history.state?.sheet).toBe(true);
    fireEvent.click(screen.getByText("Shut"));
    await settle();
    expect(window.history.state).toBeNull();
  });

  it("10c: a sheet that navigates on save stays on the new screen", async () => {
    render(<Screen save />);
    expect(window.history.state?.sheet).toBe(true);
    fireEvent.click(screen.getByText("Save"));
    await settle();
    expect(window.location.pathname).toBe("/app/next");
  });

  it("10d: a sheet opened while the last one is still stepping back stays open", async () => {
    function Two() {
      const [on, setOn] = useState<"a" | "b" | "none">("a");
      return <>
        <p>{on}</p>
        {on === "a" && <Sheet title="A" onClose={() => setOn("none")}><button type="button" onClick={() => setOn("none")}>Shut</button></Sheet>}
        {on === "b" && <Sheet title="B" onClose={() => setOn("none")}>second</Sheet>}
        <button type="button" onClick={() => setOn("b")}>Open B</button>
      </>;
    }
    render(<Two />);
    await act(async () => { fireEvent.click(screen.getByText("Shut")); });
    fireEvent.click(screen.getByText("Open B"));
    await settle();
    expect(screen.getByText("second")).toBeTruthy();
    await act(async () => { window.history.back(); await new Promise((resolve) => setTimeout(resolve, 20)); });
    expect(screen.queryByText("second")).toBeNull();
  });

  it("11: a decline reason is said to be public, and a long message counts down", () => {
    render(<DeclineSheet onClose={() => undefined} send={() => undefined} />);
    expect(screen.getByText(/Everyone in the family can read this\./)).toBeTruthy();
    cleanup();
    render(<Composer chips={[]} send={async () => true} pending={false} offline={false} />);
    fireEvent.change(screen.getByLabelText("Message the family"), { target: { value: "x".repeat(460) } });
    expect(screen.getByText("40 left")).toBeTruthy();
  });

  it("12: invite rows show the role, and Link copied stays", async () => {
    Object.assign(navigator, { clipboard: { writeText: async () => undefined } });
    vi.stubGlobal("isSecureContext", true);
    const client = fake({ "/household/checklist": { people: [{ person_id: "sam", name: "Sam", role: "Grandparent", has_agent: true, joined: false }], places_without_travel: [] } });
    client.post.mockResolvedValue({ code: "c" });
    render(<Invites client={as(client)} />);
    expect(await screen.findByText("Grandparent")).toBeTruthy();
    vi.useFakeTimers();
    try {
      fireEvent.click(screen.getByRole("button", { name: "Copy Sam’s link" }));
      await act(async () => { await vi.advanceTimersByTimeAsync(5000); });
      expect(screen.getByText("Link copied, not joined yet")).toBeTruthy();
    } finally { vi.useRealTimers(); }
  });

  it("13: a file that adds nothing says so by the file button, with no hourly line", async () => {
    const client = fake({ "/household/checklist": { people: [], places_without_travel: [] }, "/household/places": { places: [], travel: [] }, "/me/commitments": { commitments: [] } });
    render(<Calendar client={as(client)} />);
    await waitFor(() => expect((screen.getByRole("button", { name: "Connect calendar" }))).toBeTruthy());
    await act(async () => { await new Promise((resolve) => setTimeout(resolve, 0)); });
    fireEvent.change(screen.getByLabelText("Calendar file"), { target: { files: [new File(["x"], "a.ics")] } });
    const said = await screen.findByText("Nothing new. These plans are already here.");
    expect(within(said.parentElement!).getByText("Choose a calendar file")).toBeTruthy();
    expect(screen.queryByText(/We check it every hour/)).toBeNull();
  });

  it("14: a 401 in the middle of use lands on the signed-out screen", async () => {
    net.reply = async () => new Response(JSON.stringify({ detail: "no" }), { status: 401 });
    window.history.replaceState(null, "", "/app/notes");
    api.acceptSession({ token: "t", person_id: "priya", admin: false });
    render(<App />);
    await waitFor(() => expect(window.location.pathname).toBe("/app/signed-out"));
  });
});
