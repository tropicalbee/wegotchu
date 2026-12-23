import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { createApi } from "./api";
import { Join } from "./Join";

beforeEach(() => { window.localStorage.clear(); window.sessionStorage.clear(); window.history.replaceState(null, "", "/app/join"); });
afterEach(() => { cleanup(); vi.restoreAllMocks(); });

const reply = { token: "wgm_new", person_id: "priya", admin: true, recovery_code: "wgr_next456" };
const answer = (status: number, body: unknown = { detail: "server words" }) =>
  new Response(JSON.stringify(body), { status, headers: { "Content-Type": "application/json" } });

function setup(respond: () => Promise<Response>) {
  const fetch = vi.fn((_url: RequestInfo | URL, _init?: RequestInit) => respond());
  const onUnauthorized = vi.fn();
  render(<Join client={createApi({ fetch, onUnauthorized, baseUrl: "" })} />);
  return { fetch, onUnauthorized };
}

const open = () => fireEvent.click(screen.getByRole("button", { name: "I have a recovery code" }));
function signIn(code = "  wgr_old123  ") {
  open();
  fireEvent.change(screen.getByLabelText("Recovery code"), { target: { value: code } });
  fireEvent.click(screen.getByRole("button", { name: "Sign in" }));
}
const stored = () => JSON.stringify([{ ...window.localStorage }, { ...window.sessionStorage }, window.location.href]);

describe("S83 recovery code on the join screen", () => {
  it("switches to the recovery form and back, by either way", () => {
    setup(async () => answer(200, reply));
    expect(screen.getByText(/keeps track of who covered last/)).toBeTruthy();
    open();
    const field = screen.getByLabelText("Recovery code");
    expect(field.getAttribute("autocomplete")).toBe("off");
    expect(field.getAttribute("spellcheck")).toBe("false");
    expect(screen.queryByLabelText("Invitation code")).toBeNull();
    fireEvent.click(screen.getByRole("button", { name: "I have an invitation instead" }));
    expect(screen.getByLabelText("Invitation code")).toBeTruthy();
    open();
    fireEvent.click(screen.getByRole("button", { name: "Back to invitation code" }));
    expect(screen.getByLabelText("Invitation code")).toBeTruthy();
    expect(screen.getByText(/keeps track of who covered last/)).toBeTruthy();
  });

  it("sends the trimmed code, shows the new one before /app, and keeps both out of the URL and storage", async () => {
    const { fetch } = setup(async () => answer(200, reply));
    signIn();
    await screen.findByText("wgr_next456");
    expect(screen.getByRole("heading", { name: "Save your recovery code" })).toBeTruthy();
    expect(fetch).toHaveBeenCalledTimes(1);
    expect(fetch.mock.calls[0][0]).toBe("/auth/recover");
    expect(fetch.mock.calls[0][1]?.body).toBe(JSON.stringify({ recovery_code: "wgr_old123" }));
    expect(window.location.pathname).toBe("/app/join");
    expect(window.localStorage.getItem("wegotchu.token")).toBe("wgm_new");
    expect(stored()).not.toContain("wgr_");
    fireEvent.click(screen.getByRole("button", { name: "I saved it" }));
    expect(window.location.pathname).toBe("/app");
  });

  it.each([
    ["wrong or used", () => Promise.resolve(answer(401)), "That code doesn’t work. It may have been used already."],
    ["too many tries", () => Promise.resolve(answer(429)), "Too many tries. Wait a few minutes."],
    ["offline", () => Promise.reject(new TypeError("Failed to fetch")), "Can't reach wegotchu. Check your connection."],
  ])("says so when the code is %s", async (_name, respond, text) => {
    const { onUnauthorized } = setup(respond);
    signIn();
    await waitFor(() => expect(screen.getByRole("alert").textContent).toBe(text));
    expect(screen.getByLabelText("Recovery code")).toBeTruthy();
    expect(onUnauthorized).not.toHaveBeenCalled();
    expect(stored()).not.toContain("wgr_");
  });
});

describe("R1 the join fields", () => {
  it.each([["Invitation code", false], ["Recovery code", true]])("%s does not capitalise or correct", (label, recovery) => {
    setup(async () => answer(200, reply));
    if (recovery) open();
    const field = screen.getByLabelText(label);
    expect(field.getAttribute("autocapitalize")).toBe("none");
    expect(field.getAttribute("autocorrect")).toBe("off");
  });

  it("moves focus to the new field after switching, both ways", () => {
    setup(async () => answer(200, reply));
    open();
    expect(document.activeElement).toBe(screen.getByLabelText("Recovery code"));
    fireEvent.click(screen.getByRole("button", { name: "I have an invitation instead" }));
    expect(document.activeElement).toBe(screen.getByLabelText("Invitation code"));
  });
});
