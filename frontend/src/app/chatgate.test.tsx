import { act, cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { Composer, chipsFor } from "./Composer";
import { Thread } from "./Thread";
import { ApiError, type Api } from "./api";
import type { ThreadItem } from "./threadModel";

afterEach(cleanup);

const said = (text: string, id = "m1") => ({ kind: "message" as const, id, person_id: "william", name: "William", text, ts: "2026-12-23T10:00:00Z" });
const hint = "Tell the family what changed";

function client(reply: (body: { text: string; find_fix?: boolean }) => unknown, items: ThreadItem[] = []) {
  return {
    get: vi.fn(async (path: string) => {
      if (path === "/me") return { person_id: "william", name: "William" };
      if (path === "/me/inbox") return { items: [], running_run_id: null };
      if (path === "/ledger") return { people: [] };
      if (path.startsWith("/thread")) return { items, next_before: null };
      if (path.startsWith("/runs/")) return { messages: [], plans: [] };
      throw new Error(`Unexpected route ${path}`);
    }),
    post: vi.fn(async (_path: string, body: { text: string; find_fix?: boolean }) => reply(body)),
    stream: vi.fn(async (_path: string, _callback: unknown, signal: AbortSignal) => {
      await new Promise<void>((resolve) => signal.addEventListener("abort", () => resolve(), { once: true }));
    }),
    token: () => "token", download: vi.fn(), join: vi.fn(),
  } as unknown as Api & { post: ReturnType<typeof vi.fn> };
}

const box = () => screen.getByLabelText("Message the family") as HTMLTextAreaElement;
const type = (value: string) => fireEvent.change(box(), { target: { value } });
const sendIt = async (value: string) => {
  type(value);
  await act(async () => { fireEvent.keyDown(box(), { key: "Enter" }); });
};
const offering = (body: { text: string }) => ({ kind: "message", message: said(body.text), offer: true });

describe("the offer of a fix", () => {
  it("asks under the sender's message, and Find a fix posts once with find_fix", async () => {
    const api = client((body) => body.find_fix ? { kind: "change", run_id: "r1" } : offering(body));
    render(<Thread client={api} />);
    await screen.findByText(hint);
    await sendIt("Running late till 18:30");
    expect(await screen.findByText("Did a plan change?")).toBeTruthy();
    await act(async () => { fireEvent.click(screen.getByRole("button", { name: "Find a fix" })); });
    expect(api.post).toHaveBeenLastCalledWith("/chat", { text: "Running late till 18:30", find_fix: true, client_id: expect.any(String) });
    expect(screen.queryByText("Did a plan change?")).toBeNull();
    expect(screen.getAllByText("Running late till 18:30")).toHaveLength(1);
  });

  it("goes on No, without another post", async () => {
    const api = client(offering);
    render(<Thread client={api} />);
    await screen.findByText(hint);
    await sendIt("No piano today");
    await act(async () => { fireEvent.click(await screen.findByRole("button", { name: "No" })); });
    expect(screen.queryByText("Did a plan change?")).toBeNull();
    expect(api.post).toHaveBeenCalledTimes(1);
  });

  it("goes when the next message is sent", async () => {
    const api = client((body) => body.text === "ok" ? { kind: "message", message: said("ok", "m2") } : offering(body));
    render(<Thread client={api} />);
    await screen.findByText(hint);
    await sendIt("No piano today");
    await screen.findByText("Did a plan change?");
    await sendIt("ok");
    await waitFor(() => expect(screen.queryByText("Did a plan change?")).toBeNull());
  });

  it("shows which plan changed without saying the message again", async () => {
    const api = client((body) => body.find_fix ? { kind: "answer", text: "Which plan changed: Gym?" } : offering(body));
    render(<Thread client={api} />);
    await screen.findByText(hint);
    await sendIt("Running late");
    await act(async () => { fireEvent.click(await screen.findByRole("button", { name: "Find a fix" })); });
    expect(await screen.findByText("Which plan changed: Gym?")).toBeTruthy();
    expect(screen.getAllByText("Running late", { selector: "p" })).toHaveLength(1);
  });
});

describe("the run after a message", () => {
  const run = (reporter: string): ThreadItem => ({ kind: "run", run_id: "r1", reporter_id: reporter, reporter_name: "William", text: "Running late till 18:30", ts: "2026-12-23T10:01:00Z", status: "done", summary: "A fix is ready", plan_ids: [] });

  it("does not repeat the sender's words", async () => {
    render(<Thread client={client(offering, [said("Running late till 18:30"), run("william")])} />);
    await screen.findByText("A fix is ready");
    expect(screen.getAllByText("Running late till 18:30")).toHaveLength(1);
  });

  it("still says them when someone else wrote the same words", async () => {
    render(<Thread client={client(offering, [said("Running late till 18:30"), run("sarah")])} />);
    await screen.findByText("A fix is ready");
    expect(screen.getAllByText("Running late till 18:30")).toHaveLength(2);
  });
});

describe("calling wegotchu from the box", () => {
  const chips = chipsFor([{ person_id: "a", name: "Priya" }], "b");
  const show = (send = vi.fn(async () => true as boolean)) => {
    render(<Composer send={send} pending={false} offline={false} chips={chips} />);
    return send;
  };

  it("starts Running late with the name", () => {
    show();
    fireEvent.click(screen.getByRole("button", { name: "Running late" }));
    expect(box().value).toBe("@wegotchu I’m running late, till ");
  });

  it.each(["@", "hey @we", "@WeG"])("swaps the chips for one while typing %j, and completes it", async (value) => {
    show();
    type(value);
    expect(screen.queryByRole("button", { name: "Running late" })).toBeNull();
    fireEvent.click(screen.getByRole("button", { name: "@wegotchu" }));
    expect(box().value).toBe(value.slice(0, value.indexOf("@")) + "@wegotchu ");
    await waitFor(() => expect(document.activeElement).toBe(box()));
  });

  it.each(["mail me a@", "@priya", "@wegotchu ", "hello"])("keeps the usual chips for %j", (value) => {
    show();
    type(value);
    expect(screen.getByRole("button", { name: "Running late" })).toBeTruthy();
    expect(screen.queryByRole("button", { name: "@wegotchu" })).toBeNull();
  });

  it("puts the words back when sending fails", async () => {
    show(vi.fn(async () => false));
    await sendIt("see you soon");
    expect(box().value).toBe("see you soon");
  });

  it("does not overwrite what was typed since", async () => {
    let fail!: (value: boolean) => void;
    show(vi.fn(() => new Promise<boolean>((resolve) => { fail = resolve; })));
    await sendIt("see you soon");
    type("new words");
    await act(async () => { fail(false); });
    expect(box().value).toBe("new words");
  });

  it("gets the words back from the thread when the server is unreachable", async () => {
    render(<Thread client={client(() => { throw new Error("down"); })} />);
    await screen.findByText(hint);
    await sendIt("see you soon");
    await waitFor(() => expect(box().value).toBe("see you soon"));
  });

  it("says in the empty thread how to get a fix", async () => {
    render(<Thread client={client(offering)} />);
    expect(await screen.findByText("Start with @wegotchu to get a fix.")).toBeTruthy();
  });
});

describe("R1 the thread", () => {
  it.each(["No", "Find a fix"])("gives the message box focus after %s", async (name) => {
    const api = client((body) => body.find_fix ? { kind: "change", run_id: "r1" } : offering(body));
    render(<Thread client={api} />);
    await screen.findByText(hint);
    await sendIt("No piano today");
    const button = await screen.findByRole("button", { name });
    button.focus();
    await act(async () => { fireEvent.click(button); });
    expect(document.activeElement).toBe(box());
  });

  it("says a running fix in plain words", async () => {
    render(<Thread client={client(() => { throw new ApiError(409, "a run is already in progress"); })} />);
    await screen.findByText(hint);
    await sendIt("@wegotchu running late till 18:30");
    expect(await screen.findByText("wegotchu is working on a fix. Try again in a minute.")).toBeTruthy();
  });
});
