import type { Card } from "./threadModel";

export type FaceName = "open" | "waiting" | "proxy" | "ready" | "applied" | "declined" | "retrying" | "next" | "gaveup" | "closed" | "superseded" | "cancelled" | "outdated";
export type FaceAction =
  | { kind: "decide" }
  | { kind: "answerFor"; person_id: string; name: string }
  | { kind: "update" }
  | { kind: "next"; plan_id: string }
  | { kind: "none" };
export type CardFace = {
  face: FaceName; title: string; summary: string | null;
  /** Why a last resort asks this of someone; null on any other card. */
  note: string | null;
  status: string; busy: boolean; alert: boolean; spinner: boolean;
  tone: "normal" | "quiet" | "done"; ended: boolean;
  details: boolean;
  action: FaceAction;
};

const list = (names: string[]) => names.length < 2 ? names.join("") : `${names.slice(0, -1).join(", ")} and ${names[names.length - 1]}`;
const NONE: FaceAction = { kind: "none" };

/** What a plan card shows for one viewer: the face, its one sentence and its one action. The components only render this. */
export function cardFace(card: Card, viewerId: string, ctx: { pending?: boolean; failed?: boolean } = {}): CardFace {
  const decline = card.approvals.find((approval) => approval.decision === "decline");
  const decliner = decline ? (decline.person_id === viewerId ? "You" : decline.name) : "Someone";
  const others = card.approvals.filter((approval) => approval.person_id !== viewerId);
  const pending = others.filter((approval) => approval.decision === null).map((approval) => approval.name);
  const saidYes = others.filter((approval) => approval.decision === "approve").map((approval) => approval.name);
  const by = card.closes_text;
  const proxy = card.decide_for[0];
  const hasOwnDecision = card.my_decision !== "approve" && card.can_approve;

  let face: FaceName; let status: string; let action: FaceAction = NONE;
  if (card.applied) { face = "applied"; status = "Done. The family calendar is updated."; }
  else if (card.cancelled) { face = "cancelled"; status = card.cancelled_by_name ? `${card.cancelled_by_name} cancelled this plan.` : "This plan was cancelled."; }
  else if (card.outdated) { face = "outdated"; status = "The calendars changed, so this plan no longer fits."; }
  else if (card.superseded) { face = "superseded"; status = "Another plan was used."; }
  else if (card.closed || card.expired || card.state === "rejected") { face = "closed"; status = card.closed || card.expired ? "Closed. No one answered in time." : "This plan didn’t work out."; }
  else if (card.gave_up) { face = "gaveup"; status = `${decliner} can’t this time, and nothing else fits yet. Talk it through below.`; }
  else if (card.next_plan_id) { face = "next"; status = `${decliner} can’t this time. There’s another way.`; action = { kind: "next", plan_id: card.next_plan_id }; }
  else if (card.retrying) { face = "retrying"; status = `${decliner} can’t this time. We’re finding another way.`; }
  else if (card.state === "declined") { face = "declined"; status = `${decliner} can’t this time. We tried again below.`; }
  else if (card.my_decision === "decline") { face = "declined"; status = "You can’t this time. We’re finding another way."; }
  else if (card.ready_to_apply) { face = "ready"; status = "Everyone said yes."; action = { kind: "update" }; }
  else if (proxy && !hasOwnDecision) {
    face = "proxy";
    status = `${card.my_decision === "approve" ? "You said yes. " : ""}${proxy.name} hasn’t joined yet, so you can answer for them.`;
    action = { kind: "answerFor", person_id: proxy.person_id, name: proxy.name };
  } else if (card.my_decision === "approve" || !card.can_approve) {
    face = "waiting";
    const who = pending.length ? `Waiting for ${list(pending)}.` : "Waiting for the others.";
    status = card.my_decision === "approve" ? `You said yes. ${who}` : card.status_text ?? who;
  } else {
    face = "open";
    const answer = by ? `Answer by ${by}.` : "Your answer is needed.";
    status = saidYes.length ? `${list(saidYes)} said yes. ${answer}` : answer;
    action = { kind: "decide" };
  }

  const ended = face === "closed" || face === "superseded" || face === "cancelled" || face === "outdated";
  const lines = [card.mine, ...card.others].filter((line): line is string => Boolean(line));
  // Only an answer can fail to save, so only a face that still asks for one shows it.
  const failed = Boolean(ctx.failed) && (action.kind === "decide" || action.kind === "answerFor");
  if (failed) status = "Couldn’t save your answer. Check your connection and try again.";
  const noPart = !card.mine && !card.can_approve && !card.my_decision && !card.decide_for.length && !card.approvals.some((approval) => approval.person_id === viewerId);
  const off = noPart && (face === "cancelled" || face === "outdated" || face === "superseded");
  const helper = card.last_resort_person;
  const note = !card.last_resort || !helper || ended || face === "applied" ? null
    : helper.person_id === viewerId ? "You’ve helped a lot lately, and we tried everyone else first. Could you, just this once? It’s okay to say no."
    : `${helper.name} has helped a lot lately, but nobody else can today.`;
  return {
    note, face, title: off ? "This plan is off" : card.title, status, action, ended,
    summary: ended ? null : lines.length ? `${lines.join(". ")}.` : card.summary,
    busy: Boolean(ctx.pending), alert: failed,
    // Only while another way is still being looked for.
    spinner: face === "retrying" || (face === "declined" && card.state !== "declined"),
    tone: face === "applied" ? "done" : ended || ["gaveup", "next", "retrying", "declined"].includes(face) ? "quiet" : "normal",
    details: face !== "retrying" && face !== "gaveup",
  };
}
