import { act, cleanup, render, screen } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import type { Api, ServerEvent } from "./api";
import { TypingBubble } from "./ThreadStates";

afterEach(() => { cleanup(); vi.useRealTimers(); });

function fake(fails = false) {
  const seen: { path: string; signal: AbortSignal; emit: (event: ServerEvent) => void }[] = [];
  let signOut = () => undefined as void;
  const client = {
    stream: vi.fn(async (path: string, emit: (event: ServerEvent) => void, signal: AbortSignal) => {
      if (fails) throw new Error("no stream");
      seen.push({ path, signal, emit });
    }),
    onSessionChange: (listener: () => void) => { signOut = listener; return () => undefined; },
  } as unknown as Api;
  const send = (event: string, data: object = {}) => act(() => { seen[0].emit({ event, data: JSON.stringify(data) }); });
  return { client, seen, send, signOut: () => signOut() };
}
const words = () => screen.getByRole("status", { name: "wegotchu is finding a fix" }).textContent;

describe("the status while wegotchu works", () => {
  it("reads the message before there is a run, and opens no stream", () => {
    const { client, seen } = fake();
    render(<TypingBubble client={client} />);
    expect(words()).toBe("Reading your message");
    expect(seen).toHaveLength(0);
  });

  it("says each real step, keeps the last words otherwise, and shows nothing from the stream", async () => {
    const { client, seen, send } = fake();
    render(<TypingBubble client={client} runId="r 1" />);
    expect(seen[0].path).toBe("/runs/r%201/stream");
    expect(words()).toBe("Looking for a fix");
    const secret = { title: "Gym", public_text: "I would rather not", from_agent: "coordinator" };
    await send("match", secret);
    expect(words()).toBe("Checking what else this touches");
    await send("message", { ...secret, kind: "info" });
    expect(words()).toBe("Checking what else this touches");
    for (const kind of ["accept", "reject", "counter"]) {
      await send("hop", secret);
      await send("message", { ...secret, kind });
      expect(words()).toBe("Asking the family");
    }
    await send("sandbox", secret);
    expect(words()).toBe("Trying out a plan");
    await send("plans", secret);
    expect(words()).toBe("Choosing the fairest one");
    expect(document.body.textContent).not.toMatch(/Gym|rather|coordinator/);
  });

  it.each(["done", "error"])("closes the stream on %s", async (event) => {
    const { client, seen, send } = fake();
    render(<TypingBubble client={client} runId="r1" />);
    await send(event);
    expect(seen[0].signal.aborted).toBe(true);
  });

  it("closes the stream on unmount and on sign-out", () => {
    const first = fake();
    render(<TypingBubble client={first.client} runId="r1" />).unmount();
    expect(first.seen[0].signal.aborted).toBe(true);
    const second = fake();
    render(<TypingBubble client={second.client} runId="r1" />);
    second.signOut();
    expect(second.seen[0].signal.aborted).toBe(true);
  });

  it("keeps Looking for a fix when the stream fails", async () => {
    const { client } = fake(true);
    render(<TypingBubble client={client} runId="r1" />);
    await act(async () => undefined);
    expect(words()).toBe("Looking for a fix");
  });

  it("adds a quiet line after 20 seconds, not before", () => {
    vi.useFakeTimers();
    render(<TypingBubble client={fake().client} />);
    act(() => { vi.advanceTimersByTime(19_999); });
    expect(screen.queryByText("Still working. Some AI models take a little longer.")).toBeNull();
    act(() => { vi.advanceTimersByTime(1); });
    expect(screen.getByText("Still working. Some AI models take a little longer.")).toBeTruthy();
  });
});
