import { act, cleanup, fireEvent, render, screen, within } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { BellButton, ForYouSheet, scrollToPlan } from "./ForYouSheet";
import { Composer } from "./Composer";
import type { ForYou, ForYouNote } from "./forYou";

afterEach(cleanup);

const SEED_NAMES = ["Sarah", "William", "Ellie", "Emma", "Sophie"];
const note = (overrides: Partial<ForYouNote>): ForYouNote => ({ key: "k", plan_id: "p", who: "Kofi", title: "Kofi could use a hand", body: "Can you take Arun’s pickup at 17:30?", when: { by: true, text: "16:00" }, covered: false, thanks: null, ...overrides });
const NEEDS = note({ key: "approval_requested:p1", plan_id: "p1" });
const COVERED = note({ key: "plan_applied:p2", plan_id: "p2", who: "Ravi", title: "Arun’s pickup is covered", body: "Ravi takes Arun’s pickup at 17:30. Calendars are updated.", when: { by: false, text: "Mon" }, covered: true, thanks: "Thank you for taking Arun’s pickup, Ravi" });
const SAID_NO = note({ key: "plan_declined:p3", plan_id: "p3", who: "Mira", title: "Mira can’t this time", body: "We’re finding another way.", when: { by: false, text: "Yesterday" } });
const full: ForYou = { needs: [NEEDS], earlier: [SAID_NO, COVERED], count: 1 };

function setup(forYou: ForYou = full, overrides: Partial<Parameters<typeof ForYouSheet>[0]> = {}) {
  const props = { forYou, status: "ready" as const, retry: vi.fn(), placement: "screen" as const, onClose: vi.fn(), onOpenPlan: vi.fn(), onThank: vi.fn(), ...overrides };
  render(<ForYouSheet {...props} />);
  return props;
}
const dialog = () => screen.getByRole("dialog", { name: "For you" });
const noSeedNames = () => { for (const name of SEED_NAMES) expect(document.body.textContent).not.toContain(name); };

describe("For you sheet", () => {
  it("lists Needs you and Earlier with a card per note", () => {
    setup();
    const sheet = dialog();
    expect(within(sheet).getByRole("heading", { name: "Needs you" })).toBeTruthy();
    expect(within(sheet).getByRole("heading", { name: "Earlier" })).toBeTruthy();
    expect(within(sheet).getByText(NEEDS.title)).toBeTruthy();
    expect(within(sheet).getByText(NEEDS.body)).toBeTruthy();
    expect(within(sheet).getByText("16:00").parentElement?.textContent).toBe("by 16:00");
    expect(within(sheet).getByText("Yesterday")).toBeTruthy();
    expect(within(sheet).getAllByTestId("covered")).toHaveLength(1);
    expect(within(sheet).getByRole("button", { name: `${COVERED.title} ${COVERED.body} Mon` })).toBeTruthy();
    noSeedNames();
  });

  it("with nothing that needs you, the line stays and Earlier remains; with no history only the line shows", () => {
    setup({ needs: [], earlier: [COVERED], count: 0 });
    expect(within(dialog()).getByText("Nothing right now. When someone could use a hand, it shows up here.")).toBeTruthy();
    expect(within(dialog()).getByRole("heading", { name: "Earlier" })).toBeTruthy();
    cleanup();
    setup({ needs: [], earlier: [], count: 0 });
    expect(within(dialog()).getByText("Nothing right now. When someone could use a hand, it shows up here.")).toBeTruthy();
    expect(within(dialog()).queryByRole("heading", { name: "Earlier" })).toBeNull();
  });

  it("loading shows skeletons; error shows Try again, which calls retry", () => {
    setup(full, { status: "loading" });
    expect(within(dialog()).getByRole("status", { name: "Loading" })).toBeTruthy();
    expect(within(dialog()).queryByText(NEEDS.title)).toBeNull();
    cleanup();
    const props = setup(full, { status: "error" });
    expect(within(dialog()).getByText("Can’t load this right now.")).toBeTruthy();
    fireEvent.click(within(dialog()).getByRole("button", { name: "Try again" }));
    expect(props.retry).toHaveBeenCalledTimes(1);
  });

  it("tapping a card opens its plan; Say thanks hands over the draft and does not open the plan", () => {
    const props = setup();
    fireEvent.click(within(dialog()).getByRole("button", { name: `${NEEDS.title} ${NEEDS.body} by 16:00` }));
    expect(props.onOpenPlan).toHaveBeenCalledWith("p1");
    fireEvent.click(within(dialog()).getByRole("button", { name: "Say thanks" }));
    expect(props.onThank).toHaveBeenCalledWith(COVERED.thanks);
    expect(props.onOpenPlan).toHaveBeenCalledTimes(1);
  });

  it("each Say thanks button is described by its own card's title", () => {
    const other = note({ ...COVERED, key: "plan_applied:p4", plan_id: "p4", title: "Kofi’s run is covered" });
    setup({ needs: [], earlier: [COVERED, other], count: 0 });
    const titles = within(dialog()).getAllByRole("button", { name: "Say thanks" }).map((button) => document.getElementById(button.getAttribute("aria-describedby") ?? "")?.textContent);
    expect(titles).toEqual([COVERED.title, other.title]);
  });

  it("Escape and Close both close; Close is size-10 on a phone and size-9 in the panel", () => {
    const props = setup();
    const close = within(dialog()).getByRole("button", { name: "Close" });
    expect(close.className).toContain("size-10");
    fireEvent.click(close);
    expect(props.onClose).toHaveBeenCalledTimes(1);
    fireEvent.keyDown(dialog(), { key: "Escape" });
    expect(props.onClose).toHaveBeenCalledTimes(2);
    cleanup();
    setup(full, { placement: "panel" });
    expect(within(dialog()).getByRole("button", { name: "Close" }).className).toContain("size-9");
  });

  it("panel placement uses the panel width and screen placement does not", () => {
    setup(full, { placement: "panel" });
    expect(dialog().className).toContain("w-[24.5rem]");
    cleanup();
    setup();
    expect(dialog().className).not.toContain("w-[24.5rem]");
  });
});

describe("accessibility", () => {
  it("scrollToPlan scrolls smoothly unless the person asked for reduced motion", () => {
    const element = document.createElement("div");
    element.id = "plan-p1";
    const scroll = vi.fn();
    element.scrollIntoView = scroll;
    document.body.appendChild(element);
    const original = window.matchMedia;
    try {
      for (const reduce of [false, true]) {
        window.matchMedia = ((query: string) => ({ matches: reduce && query === "(prefers-reduced-motion: reduce)" })) as typeof window.matchMedia;
        scrollToPlan("p1");
      }
    } finally {
      window.matchMedia = original;
      element.remove();
    }
    expect(scroll.mock.calls.map(([options]) => options.behavior)).toEqual(["smooth", "auto"]);
  });

  it("the card's focus ring is inset, so the scrolling list cannot clip it", () => {
    setup();
    expect(within(dialog()).getByRole("button", { name: `${NEEDS.title} ${NEEDS.body} by 16:00` }).className).toContain("focus-visible:ring-inset");
  });

  it("the phone sheet clears the home bar; the laptop panel does not need to", () => {
    setup();
    expect(dialog().className).toContain("pb-[max(1rem,env(safe-area-inset-bottom))]");
    cleanup();
    setup(full, { placement: "panel" });
    expect(dialog().className).not.toContain("safe-area-inset-bottom");
    expect(dialog().className).toContain("pb-4");
  });
});

describe("bell", () => {
  it("one thing waiting reads as singular", () => {
    render(<BellButton count={1} onClick={() => undefined} />);
    expect(screen.getByRole("button", { name: "For you, 1 needs you" })).toBeTruthy();
  });

  it("count 0 has no badge, 2 shows 2, 12 shows 9+", () => {
    const { rerender } = render(<BellButton count={0} onClick={() => undefined} />);
    expect(screen.getByRole("button", { name: "For you" }).textContent).toBe("");
    rerender(<BellButton count={2} onClick={() => undefined} />);
    expect(screen.getByRole("button", { name: "For you, 2 need you" }).textContent).toBe("2");
    rerender(<BellButton count={12} onClick={() => undefined} />);
    expect(screen.getByRole("button", { name: "For you, 12 need you" }).textContent).toBe("9+");
  });

  it("scrollToPlan scrolls the plan card and does nothing when it is missing", () => {
    const element = document.createElement("div");
    element.id = "plan-p1";
    const scroll = vi.fn();
    element.scrollIntoView = scroll;
    document.body.appendChild(element);
    scrollToPlan("p1");
    expect(scroll).toHaveBeenCalledTimes(1);
    expect(() => scrollToPlan("nope")).not.toThrow();
    element.remove();
  });
});

describe("composer draft", () => {
  it("a draft fills the box; a new id replaces typed text; the same id again leaves it alone", async () => {
    const frame = vi.spyOn(window, "requestAnimationFrame").mockImplementation((callback) => { callback(0); return 0; });
    const props = { send: vi.fn(async () => undefined), pending: false, offline: false, chips: [] };
    const { rerender } = render(<Composer {...props} draft={{ id: 1, text: "Thank you, Ravi" }} />);
    const box = screen.getByLabelText("Message the family") as HTMLTextAreaElement;
    expect(box.value).toBe("Thank you, Ravi");
    expect(document.activeElement).toBe(box);
    fireEvent.change(box, { target: { value: "Thank you so much, Ravi" } });
    await act(async () => rerender(<Composer {...props} draft={{ id: 1, text: "Thank you, Ravi" }} />));
    expect(box.value).toBe("Thank you so much, Ravi");
    await act(async () => rerender(<Composer {...props} draft={{ id: 2, text: "Thank you, Kofi" }} />));
    expect(box.value).toBe("Thank you, Kofi");
    expect(props.send).not.toHaveBeenCalled();
    frame.mockRestore();
  });
});
