import { act, cleanup, fireEvent, render, renderHook, screen, waitFor } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { RunIt } from "../landing/Sections";
import { RecoveryCode } from "./Access";
import { ApiError, type Api } from "./api";
import { COPY_FAILED, copyText } from "./copy";
import { answerTime } from "./forYou";
import { useThread } from "./useThread";

afterEach(() => { cleanup(); vi.unstubAllGlobals(); });

/** Plain http: no clipboard API, and jsdom has no execCommand of its own. */
function insecure(execCommand: (command: string) => boolean) {
  vi.stubGlobal("navigator", { onLine: true });
  Object.defineProperty(document, "execCommand", { configurable: true, value: vi.fn(execCommand) });
}

describe("copyText", () => {
  it("copies through a hidden textarea and gives focus back", async () => {
    let selected = "";
    insecure(() => { const area = document.activeElement as HTMLTextAreaElement; selected = area.value.slice(area.selectionStart, area.selectionEnd); return true; });
    render(<button type="button">Here</button>);
    screen.getByRole("button").focus();
    expect(await copyText("http://192.168.1.20:8000/x")).toBe(true);
    expect(selected).toBe("http://192.168.1.20:8000/x");
    expect(document.querySelector("textarea")).toBeNull();
    expect(document.activeElement).toBe(screen.getByRole("button"));
  });

  it("uses the clipboard API when it exists, and reports false when both ways fail", async () => {
    const writeText = vi.fn(async () => {});
    vi.stubGlobal("navigator", { clipboard: { writeText } });
    expect(await copyText("abc")).toBe(true);
    expect(writeText).toHaveBeenCalledWith("abc");
    insecure(() => false);
    expect(await copyText("abc")).toBe(false);
  });

  it.each([
    ["the recovery code", <RecoveryCode code="abc-def" />, "Copy"],
    ["the landing commands", <RunIt />, /copy/i],
  ])("says so when %s cannot be copied", async (_what, element, name) => {
    insecure(() => false);
    render(element);
    fireEvent.click(screen.getByRole("button", { name }));
    expect(await screen.findByText(COPY_FAILED)).toBeTruthy();
  });
});

describe("answerTime", () => {
  // 18:00 on Tue 15 Dec in the string's own -08:00 zone is already Wed 16 Dec in UTC.
  const now = new Date("2026-12-16T02:00:00Z");
  it.each([
    ["2026-12-15T21:00:00-08:00", "21:00"],
    ["2026-12-16T09:00:00-08:00", "Wed 09:00"],
    ["2026-12-21T09:00:00-08:00", "Mon 09:00"],
    ["2026-12-22T09:00:00-08:00", "22 Dec 09:00"],
    ["2027-01-09T09:00:00-08:00", "9 Jan 09:00"],
  ])("%s reads %s", (iso, expected) => {
    expect(answerTime(iso, now)).toBe(expected);
  });
});

const run = (run_id: string, plan_id: string) => ({ kind: "run", run_id, reporter_id: "kofi", reporter_name: "Kofi", text: run_id, ts: `2026-12-15T1${run_id.slice(-1)}:00:00Z`, status: "done", summary: null, plan_ids: [plan_id], retry: false });
function threadClient(get: (path: string) => Promise<unknown>) {
  return { get: vi.fn(async (path: string) => path === "/me" ? { person_id: "priya", name: "Priya" } : path === "/ledger" ? { people: [] } : get(path)), stream: () => new Promise(() => {}) } as unknown as Api;
}

describe("useThread", () => {
  it("a refresh that finishes after a newer one writes nothing", async () => {
    let release!: (page: unknown) => void;
    let calls = 0;
    const page = (items: unknown[]) => ({ items, next_before: null });
    const client = threadClient(async (path) => {
      if (path !== "/thread") return path.startsWith("/runs/") ? {} : { plan_id: path.split("/")[2] };
      calls += 1;
      return calls === 1 ? new Promise((resolve) => { release = resolve; }) : page([run("run2", "p2")]);
    });
    const { result } = renderHook(() => useThread(client));
    await waitFor(() => expect(calls).toBe(1));
    act(() => { window.dispatchEvent(new Event("online")); });
    await waitFor(() => expect(result.current.settled).toBe(true));
    await act(async () => { release(page([run("run1", "p1")])); });
    expect(result.current.state.items.map((item) => item.kind === "run" && item.run_id)).toEqual(["run2"]);
  });

  it("one card the server refuses leaves the other cards loading", async () => {
    const client = threadClient(async (path) => {
      if (path === "/thread") return { items: [run("run1", "bad"), run("run2", "good")], next_before: null };
      if (path === "/plans/bad/card") throw new ApiError(409, "this plan cannot be read");
      return path.startsWith("/runs/") ? {} : { plan_id: "good" };
    });
    const { result } = renderHook(() => useThread(client));
    await waitFor(() => expect(result.current.state.cards.good).toBeTruthy());
    expect(result.current.error).toBe("");
  });
});
