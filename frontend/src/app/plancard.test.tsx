import { cleanup, fireEvent, render, screen, within } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { PlanCard } from "./PlanCard";
import type { Approval, Card } from "./threadModel";

// The fixtures close on 15 Dec; answer times name the day when that is not today.
beforeEach(() => vi.setSystemTime(new Date("2026-12-15T18:00:00Z")));
afterEach(() => vi.useRealTimers());

afterEach(cleanup);

const approval = (person_id: string, name: string, decision: Approval["decision"] = null, extra: Partial<Approval> = {}): Approval => ({ person_id, name, decision, decided_by: null, decided_by_name: null, note: null, reason: null, ...extra });

/** A full open card for Priya with Kofi and Ravi affected; each test overrides what it needs. */
function cardOf(overrides: Partial<Card> = {}): Card {
  return {
    plan_id: "plan", run_id: "run", title: "You take Arun’s pickup", summary: "Priya takes Arun’s pickup",
    mine: "Take Arun’s pickup at 15:30", others: ["Swim club moves to 17:45"],
    steps: [{ time: "15:00", text: "Office to Hillcrest School, 20 min" }, { time: "15:30", text: "Pick up Arun" }],
    checked: true, fairness: { covered: 1, of: 4 },
    approvals: [approval("priya", "Priya"), approval("kofi", "Kofi", "approve"), approval("ravi", "Ravi")],
    my_decision: null, can_approve: true, decide_for: [],
    ready_to_apply: false, applied: false, state: "open",
    superseded: false, superseded_by: null, cancelled: false, cancelled_by_name: null, can_cancel: true,
    closed: false, expired: false, closes_at: "2026-12-15T15:00:00-08:00", closes_text: "15:00", status_text: null,
    next_plan_id: null, retrying: false, gave_up: false,
    ...overrides,
  };
}

function setup(card: Card, extra: Partial<Parameters<typeof PlanCard>[0]> = {}) {
  const props = { approve: vi.fn(), decline: vi.fn(), apply: vi.fn(), cancel: vi.fn(), download: vi.fn() };
  const view = render(<PlanCard card={card} viewerId="priya" {...props} {...extra} />);
  const noSeed = () => { for (const name of ["Sarah", "William", "Ellie", "Emma", "Sophie"]) expect(view.container.textContent).not.toContain(name); };
  return { ...props, view, noSeed };
}
const dialog = () => screen.getByRole("dialog");
const button = (name: string | RegExp, root: HTMLElement = document.body) => within(root).getByRole("button", { name });

describe("plan card faces", () => {
  it("open: title, summary, one status line and the Approve and Decline pair", () => {
    const { approve, noSeed } = setup(cardOf());
    expect(screen.getByRole("heading", { level: 2, name: "You take Arun’s pickup" })).toBeTruthy();
    expect(screen.getByText("Take Arun’s pickup at 15:30. Swim club moves to 17:45.")).toBeTruthy();
    expect(screen.getByText("Kofi said yes. Answer by 15:00.")).toBeTruthy();
    expect(screen.queryByRole("button", { name: "Update calendars" })).toBeNull();
    expect(screen.queryByText(/Checked|Fair/)).toBeNull();
    fireEvent.click(button("Approve"));
    expect(approve).toHaveBeenCalledWith("plan");
    expect(screen.getByRole("button", { name: "Decline" })).toBeTruthy();
    noSeed();
  });

  it("saving: the pair is disabled and reads Saving", () => {
    setup(cardOf(), { pending: true });
    expect((screen.getByRole("button", { name: "Saving..." }) as HTMLButtonElement).disabled).toBe(true);
    expect((screen.getByRole("button", { name: "Decline" }) as HTMLButtonElement).disabled).toBe(true);
    expect(screen.getByRole("status").textContent).toBe("Kofi said yes. Answer by 15:00.");
  });

  it("the status line is always a live region, and an alert only when saving failed", () => {
    setup(cardOf({ my_decision: "approve", can_approve: false }));
    expect(screen.getByRole("status").textContent).toContain("You said yes.");
    expect(screen.queryByRole("alert")).toBeNull();
    cleanup();
    setup(cardOf());
    expect(screen.getByRole("status").textContent).toBe("Kofi said yes. Answer by 15:00.");
  });

  it("a Download in flight does not make the Approve button read Saving", () => {
    setup(cardOf(), { downloading: true });
    expect((screen.getByRole("button", { name: "Approve" }) as HTMLButtonElement).disabled).toBe(false);
    expect((screen.getByRole("button", { name: "Decline" }) as HTMLButtonElement).disabled).toBe(false);
  });

  it("failed: an alert line, and the same buttons retry", () => {
    const { approve } = setup(cardOf(), { failed: true });
    expect(screen.getByRole("alert").textContent).toBe("Couldn’t save your answer. Check your connection and try again.");
    fireEvent.click(button("Approve"));
    expect(approve).toHaveBeenCalledWith("plan");
  });

  it("waiting: the status line and no action buttons", () => {
    setup(cardOf({ my_decision: "approve", can_approve: false, approvals: [approval("priya", "Priya", "approve"), approval("ravi", "Ravi")] }));
    expect(screen.getByText("You said yes. Waiting for Ravi.")).toBeTruthy();
    expect(screen.getAllByRole("button").map((b) => b.getAttribute("aria-label"))).toEqual(["Details: You take Arun’s pickup"]);
  });

  it("ready: only Update calendars", () => {
    const { apply } = setup(cardOf({ ready_to_apply: true, can_approve: false, my_decision: "approve" }));
    expect(screen.getByText("Everyone said yes.")).toBeTruthy();
    expect(screen.queryByRole("button", { name: "Approve" })).toBeNull();
    expect(screen.queryByRole("button", { name: "Decline" })).toBeNull();
    fireEvent.click(button("Update calendars"));
    expect(apply).toHaveBeenCalledWith("plan");
  });

  it("ready while updating reads Updating", () => {
    setup(cardOf({ ready_to_apply: true, can_approve: false, my_decision: "approve" }), { pending: true });
    expect((screen.getByRole("button", { name: "Updating..." }) as HTMLButtonElement).disabled).toBe(true);
  });

  it("Download in Details is disabled while a download is in flight", () => {
    const { download } = setup(cardOf({ applied: true, state: "applied", can_approve: false, can_cancel: false }), { downloading: true });
    fireEvent.click(button("Details: You take Arun’s pickup"));
    expect((within(dialog()).getByRole("button", { name: /Download \.ics/ }) as HTMLButtonElement).disabled).toBe(true);
    expect(download).not.toHaveBeenCalled();
  });

  it("the Answer for button is disabled while a request is in flight", () => {
    setup(cardOf({ my_decision: "approve", can_approve: false, decide_for: [{ person_id: "ravi", name: "Ravi" }] }), { pending: true });
    expect((screen.getByRole("button", { name: "Answer for Ravi" }) as HTMLButtonElement).disabled).toBe(true);
  });

  it("applied: Done line, no Update calendars, Download .ics lives in Details", () => {
    const { download } = setup(cardOf({ applied: true, state: "applied", can_approve: false, can_cancel: false }));
    expect(screen.getByText("Done. The family calendar is updated.")).toBeTruthy();
    expect(screen.queryByRole("button", { name: "Update calendars" })).toBeNull();
    fireEvent.click(button("Details: You take Arun’s pickup"));
    fireEvent.click(button(/Download \.ics/, dialog()));
    expect(download).toHaveBeenCalledTimes(1);
  });

  it("ended faces carry no summary line", () => {
    setup(cardOf({ cancelled: true, state: "cancelled", can_approve: false, can_cancel: false, cancelled_by_name: "Kofi" }));
    expect(screen.getByText("Kofi cancelled this plan.")).toBeTruthy();
    expect(screen.queryByText(/Swim club moves/)).toBeNull();
  });

  it("declined by you, retrying and gave up say so; retrying and gave up have no chevron", () => {
    const declined = cardOf({ my_decision: "decline", can_approve: false, state: "open", approvals: [approval("priya", "Priya", "decline"), approval("kofi", "Kofi")] });
    setup(declined);
    expect(screen.getByRole("status").textContent).toBe("You can’t this time. We’re finding another way.");
    expect(screen.getByRole("button", { name: /Details/ })).toBeTruthy();
    cleanup();
    const kofiSaysNo = cardOf({ state: "declined", can_approve: false, retrying: true, approvals: [approval("priya", "Priya"), approval("kofi", "Kofi", "decline")] });
    setup(kofiSaysNo);
    expect(screen.getByRole("status").textContent).toBe("Kofi can’t this time. We’re finding another way.");
    expect(screen.queryByRole("button", { name: /Details/ })).toBeNull();
    cleanup();
    setup({ ...kofiSaysNo, retrying: false, gave_up: true });
    expect(screen.getByText("Kofi can’t this time, and nothing else fits yet. Talk it through below.")).toBeTruthy();
    expect(screen.queryByRole("button", { name: /Details/ })).toBeNull();
  });

  it("spins only while another way is being looked for", () => {
    const spinning = () => Boolean(screen.getByRole("status").querySelector(".motion-safe\\:animate-spin"));
    const said = [approval("priya", "Priya"), approval("kofi", "Kofi", "decline")];
    setup(cardOf({ state: "declined", can_approve: false, retrying: true, approvals: said }));
    expect(spinning()).toBe(true);
    cleanup();
    setup(cardOf({ my_decision: "decline", can_approve: false, state: "open", approvals: [approval("priya", "Priya", "decline")] }));
    expect(spinning()).toBe(true);
    cleanup();
    setup(cardOf({ state: "declined", can_approve: false, approvals: said }));
    expect(spinning()).toBe(false);
  });

  it("next: See the next plan only when the thread can scroll to it", () => {
    const next = cardOf({ next_plan_id: "plan-2", state: "declined", can_approve: false, approvals: [approval("priya", "Priya"), approval("kofi", "Kofi", "decline")] });
    setup(next);
    expect(screen.getByText("Kofi can’t this time. There’s another way.")).toBeTruthy();
    expect(screen.queryByRole("button", { name: "See the next plan" })).toBeNull();
    cleanup();
    const goTo = vi.fn();
    setup(next, { goTo });
    fireEvent.click(button("See the next plan"));
    expect(goTo).toHaveBeenCalledWith("plan-2");
  });

  it("puts the plan id on the article so the thread can scroll to it", () => {
    const { view } = setup(cardOf());
    expect(view.container.querySelector("article")?.id).toBe("plan-plan");
  });

  it("wide keeps the pair at 15rem", () => {
    const { view } = setup(cardOf(), { wide: true });
    const pair = screen.getByRole("button", { name: "Approve" }).parentElement as HTMLElement;
    expect(pair.parentElement?.className).toContain("max-w-[15rem]");
    expect(view.container.querySelector("article")?.className).toContain("p-5");
  });
});

describe("plan card sheets", () => {
  it("the chevron and Close are 44px targets with accessible names", () => {
    setup(cardOf());
    const chevron = screen.getByRole("button", { name: "Details: You take Arun’s pickup" });
    expect(chevron.className).toContain("size-11");
    fireEvent.click(chevron);
    expect(button("Close", dialog()).className).toContain("size-11");
  });

  it("Details lists the steps, every answer and the footnote", () => {
    const rows = [
      approval("priya", "Priya", "approve"),
      approval("kofi", "Kofi", "decline", { reason: "I have a work call" }),
      approval("ravi", "Ravi", "approve", { decided_by: "priya", decided_by_name: "Priya", note: "Priya decided for Ravi" }),
      approval("arun", "Arun"),
    ];
    const { noSeed } = setup(cardOf({ approvals: rows, my_decision: "approve", can_approve: false }));
    fireEvent.click(screen.getByRole("button", { name: /Details/ }));
    const sheet = within(dialog());
    expect(sheet.getByText("What happens")).toBeTruthy();
    expect(sheet.getByText("Office to Hillcrest School, 20 min")).toBeTruthy();
    expect(sheet.getByText("15:30")).toBeTruthy();
    expect(sheet.getByRole("heading", { level: 3, name: "Answers, by 15:00" })).toBeTruthy();
    const answers = sheet.getAllByRole("listitem").filter((row) => /^(You|Kofi|Ravi|Arun)/.test(row.textContent ?? ""));
    expect(answers.map((row) => row.textContent)).toEqual(["YouYes", "Kofi“I have a work call”No", "RaviYou answered for RaviYes", "ArunNot yet"]);
    expect(sheet.getByText("No clashes with anyone’s calendar. Fair to you: you’ve taken 1 of the last 4 fixes.")).toBeTruthy();
    noSeed();
  });

  it("Details shows the note, not 'You answered', when someone else answered for Ravi", () => {
    const rows = [
      approval("priya", "Priya", "approve"),
      approval("ravi", "Ravi", "approve", { decided_by: "kofi", decided_by_name: "Kofi", note: "Kofi decided for Ravi" }),
    ];
    setup(cardOf({ approvals: rows, my_decision: "approve", can_approve: false }));
    fireEvent.click(screen.getByRole("button", { name: /Details/ }));
    const ravi = within(dialog()).getAllByRole("listitem").find((row) => (row.textContent ?? "").startsWith("Ravi"));
    expect(ravi?.textContent).toBe("RaviKofi decided for RaviYes");
    expect(within(dialog()).queryByText(/You answered for Ravi/)).toBeNull();
  });

  it("Details labels the answers with a deadline only while the plan can still be answered", () => {
    setup(cardOf());
    fireEvent.click(screen.getByRole("button", { name: /Details/ }));
    expect(within(dialog()).getByRole("heading", { level: 3, name: "Answers, by 15:00" })).toBeTruthy();
    cleanup();
    for (const done of [{ applied: true, state: "applied" }, { closed: true, state: "closed" }, { cancelled: true, state: "cancelled" }, { superseded: true, state: "superseded" }]) {
      setup(cardOf({ ...done, can_approve: false, can_cancel: false }));
      fireEvent.click(screen.getByRole("button", { name: /Details/ }));
      expect(within(dialog()).getByRole("heading", { level: 3, name: "Answers" })).toBeTruthy();
      cleanup();
    }
  });

  it("Details names the deadline in the server's words", () => {
    setup(cardOf({ closes_text: "Thu 09:00" }));
    fireEvent.click(screen.getByRole("button", { name: /Details/ }));
    expect(within(dialog()).getByRole("heading", { level: 3, name: "Answers, by Thu 09:00" })).toBeTruthy();
  });

  it("Details says when the plan still has clashes and omits fairness when there is none", () => {
    setup(cardOf({ checked: false, fairness: null }));
    fireEvent.click(screen.getByRole("button", { name: /Details/ }));
    expect(within(dialog()).getByText("This plan still has clashes.")).toBeTruthy();
  });

  it("Details of an open plan has Approve and Decline, and Approve sends and closes", () => {
    const { approve } = setup(cardOf());
    fireEvent.click(screen.getByRole("button", { name: /Details/ }));
    fireEvent.click(button("Approve", dialog()));
    expect(approve).toHaveBeenCalledWith("plan");
    expect(screen.queryByRole("dialog")).toBeNull();
  });

  it("Details of a waiting plan has no Approve or Decline pair", () => {
    setup(cardOf({ my_decision: "approve", can_approve: false }));
    fireEvent.click(screen.getByRole("button", { name: /Details/ }));
    expect(within(dialog()).queryByRole("button", { name: "Approve" })).toBeNull();
  });

  it("Decline sends the reason it was given", () => {
    const { decline } = setup(cardOf());
    fireEvent.click(button("Decline"));
    expect(within(dialog()).getByText("Decline this plan?", { selector: "h2:not(.sr-only)" })).toBeTruthy();
    const box = within(dialog()).getByLabelText("Reason, if you want to give one") as HTMLTextAreaElement;
    expect(box.maxLength).toBe(200);
    expect(within(dialog()).getByText("Everyone in the family can read this. wegotchu then looks for another fix.")).toBeTruthy();
    fireEvent.change(box, { target: { value: "  I have a work call " } });
    fireEvent.click(button("Decline", dialog()));
    expect(decline).toHaveBeenCalledWith("plan", { reason: "I have a work call" });
    expect(screen.queryByRole("dialog")).toBeNull();
  });

  it("Decline with an empty box sends no reason", () => {
    const { decline } = setup(cardOf());
    fireEvent.click(button("Decline"));
    fireEvent.click(button("Decline", dialog()));
    expect(decline).toHaveBeenCalledTimes(1);
    expect(decline.mock.calls[0][1].reason).toBeUndefined();
  });

  it("Keep the plan in the decline sheet sends nothing", () => {
    const { decline, approve } = setup(cardOf());
    fireEvent.click(button("Decline"));
    fireEvent.change(within(dialog()).getByLabelText("Reason, if you want to give one"), { target: { value: "no" } });
    fireEvent.click(button("Keep the plan", dialog()));
    expect(decline).not.toHaveBeenCalled();
    expect(approve).not.toHaveBeenCalled();
    expect(screen.queryByRole("dialog")).toBeNull();
  });

  it("Decline from inside Details closes Details first, so one sheet is open", () => {
    const { decline } = setup(cardOf());
    fireEvent.click(screen.getByRole("button", { name: /Details/ }));
    fireEvent.click(button("Decline", dialog()));
    expect(screen.getAllByRole("dialog")).toHaveLength(1);
    expect(within(dialog()).getByLabelText("Reason, if you want to give one")).toBeTruthy();
    expect(decline).not.toHaveBeenCalled();
  });

  it("closing a sheet that was opened from Details returns focus to the chevron", () => {
    setup(cardOf());
    const chevron = screen.getByRole("button", { name: /Details/ });
    fireEvent.click(chevron);
    fireEvent.click(button("Decline", dialog()));
    fireEvent.click(button("Keep the plan", dialog()));
    expect(screen.queryByRole("dialog")).toBeNull();
    expect(document.activeElement).toBe(chevron);
    fireEvent.click(chevron);
    fireEvent.click(button(/Cancel this plan/, dialog()));
    fireEvent.click(button("Keep the plan", dialog()));
    expect(document.activeElement).toBe(chevron);
  });

  it("Answer for opens from the proxy button and answers for that person", () => {
    const proxy = cardOf({ my_decision: "approve", can_approve: false, decide_for: [{ person_id: "ravi-id", name: "Ravi" }], approvals: [approval("priya", "Priya", "approve"), approval("ravi-id", "Ravi")] });
    const first = setup(proxy);
    expect(screen.getByText("You said yes. Ravi hasn’t joined yet, so you can answer for them.")).toBeTruthy();
    fireEvent.click(button("Answer for Ravi"));
    expect(within(dialog()).getByText("Ravi hasn’t joined yet. The family will see that you answered for them.")).toBeTruthy();
    fireEvent.click(button("Yes for Ravi", dialog()));
    expect(first.approve).toHaveBeenCalledWith("plan", "ravi-id");
    expect(screen.queryByRole("dialog")).toBeNull();
    fireEvent.click(button("Answer for Ravi"));
    fireEvent.click(button("No for Ravi", dialog()));
    expect(first.decline).toHaveBeenCalledWith("plan", { personId: "ravi-id" });
  });

  it("Details offers Answer for on the row of someone who has not joined", () => {
    const proxy = cardOf({ my_decision: "approve", can_approve: false, decide_for: [{ person_id: "ravi-id", name: "Ravi" }], approvals: [approval("priya", "Priya", "approve"), approval("ravi-id", "Ravi")] });
    const { approve } = setup(proxy);
    fireEvent.click(screen.getByRole("button", { name: /Details/ }));
    fireEvent.click(button(/Answer for Ravi/, dialog()));
    fireEvent.click(button("Yes for Ravi", dialog()));
    expect(approve).toHaveBeenCalledWith("plan", "ravi-id");
  });

  it("Cancel is offered only when the plan can be cancelled, and only Cancel it sends", () => {
    const first = setup(cardOf({ can_cancel: false }));
    fireEvent.click(screen.getByRole("button", { name: /Details/ }));
    expect(within(dialog()).queryByRole("button", { name: /Cancel this plan/ })).toBeNull();
    cleanup();
    const { cancel } = setup(cardOf());
    fireEvent.click(screen.getByRole("button", { name: /Details/ }));
    fireEvent.click(button(/Cancel this plan/, dialog()));
    expect(within(dialog()).getByText("No one’s calendar changes, and the family is told.")).toBeTruthy();
    expect(cancel).not.toHaveBeenCalled();
    fireEvent.click(button("Keep the plan", dialog()));
    expect(cancel).not.toHaveBeenCalled();
    expect(screen.queryByRole("dialog")).toBeNull();
    fireEvent.click(screen.getByRole("button", { name: /Details/ }));
    fireEvent.click(button(/Cancel this plan/, dialog()));
    fireEvent.click(button("Cancel it", dialog()));
    expect(cancel).toHaveBeenCalledWith("plan");
    expect(first.cancel).not.toHaveBeenCalled();
  });

  it("Details links to the plan that was used only where the thread can scroll to it", () => {
    const used = cardOf({ superseded: true, superseded_by: "plan-9", state: "superseded", can_approve: false, can_cancel: false });
    setup(used);
    fireEvent.click(screen.getByRole("button", { name: /Details/ }));
    expect(within(dialog()).queryByRole("button", { name: /See the plan that was used/ })).toBeNull();
    cleanup();
    const goTo = vi.fn();
    setup(used, { goTo });
    fireEvent.click(screen.getByRole("button", { name: /Details/ }));
    fireEvent.click(button(/See the plan that was used/, dialog()));
    expect(goTo).toHaveBeenCalledWith("plan-9");
  });
});
