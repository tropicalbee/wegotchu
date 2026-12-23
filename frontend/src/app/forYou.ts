import type { Card } from "./threadModel";

type Common = { run_id: string; plan_id: string; reporter_id: string | null; reporter_name: string | null; title: string; summary: string; mine: string | null };
export type InboxItem =
  | (Common & { kind: "approval_requested"; created_at: string; closes_at?: string | null; closes_text?: string | null; last_resort?: boolean; last_resort_person?: { person_id: string; name: string } | null })
  | (Common & { kind: "plan_applied"; applied_at: string; taker_id: string | null; taker_name: string | null })
  | (Common & { kind: "plan_declined"; person_id: string; declined_at: string | null })
  | (Common & { kind: "plan_cancelled"; person_id: string | null; event: string | null; cancelled_at: string | null });
export type Inbox = { items: InboxItem[]; running_run_id: string | null };
export type ForYouNote = {
  key: string;
  plan_id: string;
  /** Name for the face; null draws "?". */
  who: string | null;
  title: string;
  body: string;
  /** `by` renders "by <time>"; text is an answer time or a day label. */
  when: { by: boolean; text: string } | null;
  covered: boolean;
  /** Composer draft for Say thanks, or null for no button. */
  thanks: string | null;
};
export type ForYou = { needs: ForYouNote[]; earlier: ForYouNote[]; count: number };
export type ForYouInput = {
  inbox: InboxItem[];
  /** Read only for declined items: the decline reason and what happens next. */
  cards: Record<string, Card>;
  people: { person_id: string; name: string }[];
  viewerId: string;
  now: Date;
};

const WEEKDAYS = ["Sun", "Mon", "Tue", "Wed", "Thu", "Fri", "Sat"];
const MONTHS = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"];
const DAY_MS = 86_400_000;

const lowerFirst = (text: string) => text.charAt(0).toLowerCase() + text.slice(1);
const sentence = (text: string) => (text ? `${text}.` : "");
const firstName = (name: string) => name.trim().split(/\s+/)[0] ?? name;
/** The string's date and how many days before today it falls, compared at the string's own offset, not the machine's. */
function daysAgo(iso: string, now: Date) {
  const match = /^(\d{4})-(\d{2})-(\d{2})T[\d:.]+(Z|[+-]\d{2}:\d{2})$/.exec(iso ?? "");
  if (!match || Number.isNaN(now.getTime())) return null;
  const [, year, month, day, zone] = match;
  const offset = zone === "Z" ? 0 : (zone[0] === "-" ? -1 : 1) * (Number(zone.slice(1, 3)) * 60 + Number(zone.slice(4, 6)));
  const local = new Date(now.getTime() + offset * 60_000);
  const today = Date.UTC(local.getUTCFullYear(), local.getUTCMonth(), local.getUTCDate());
  const then = Date.UTC(Number(year), Number(month) - 1, Number(day));
  return { days: Math.round((today - then) / DAY_MS), weekday: WEEKDAYS[new Date(then).getUTCDay()], date: `${Number(day)} ${MONTHS[Number(month) - 1]}` };
}

/** Today, Yesterday, a weekday within the week, else "9 Dec". */
export function dayLabel(iso: string, now: Date): string {
  const at = daysAgo(iso, now);
  if (!at) return "";
  if (at.days === 0) return "Today";
  if (at.days === 1) return "Yesterday";
  return at.days > 1 && at.days < 7 ? at.weekday : at.date;
}

function needsNote(item: Extract<InboxItem, { kind: "approval_requested" }>, viewerId: string): ForYouNote {
  const asker = item.reporter_id && item.reporter_id !== viewerId ? item.reporter_name : null;
  // The backend joins several changes with ". ", which cannot follow "Can you".
  const question = !item.mine ? sentence(item.summary) : item.mine.includes(". ") ? `Could you help? ${item.mine}.` : `Can you ${lowerFirst(item.mine)}?`;
  return {
    key: `${item.kind}:${item.plan_id}`,
    plan_id: item.plan_id,
    who: item.reporter_name,
    title: asker ? `${firstName(asker)} could use a hand` : item.title,
    body: item.last_resort && item.last_resort_person?.person_id === viewerId ? `We tried everyone else first. ${question}` : question,
    when: item.closes_text ? { by: true, text: item.closes_text } : null,
    covered: false,
    thanks: null,
  };
}

function appliedNote(item: Extract<InboxItem, { kind: "plan_applied" }>, viewerId: string, now: Date): ForYouNote {
  const label = dayLabel(item.applied_at, now);
  // Short enough to sit on one line in the message box on a phone.
  const thanks = item.taker_id && item.taker_name && item.taker_id !== viewerId ? `Thank you so much, ${firstName(item.taker_name)}` : null;
  return {
    key: `${item.kind}:${item.plan_id}`,
    plan_id: item.plan_id,
    who: item.taker_name ?? item.reporter_name,
    title: item.title,
    body: [sentence(item.summary), "Calendars are updated."].filter(Boolean).join(" "),
    when: label ? { by: false, text: label } : null,
    covered: true,
    thanks,
  };
}

function declinedNote(item: Extract<InboxItem, { kind: "plan_declined" }>, card: Card, input: ForYouInput): ForYouNote {
  const you = item.person_id === input.viewerId;
  const name = input.people.find((person) => person.person_id === item.person_id)?.name ?? null;
  const reason = card.approvals.find((approval) => approval.person_id === item.person_id)?.reason?.trim();
  const tail = card.outdated ? "The calendars changed, so this plan no longer fits." : card.gave_up ? "Nothing else fits yet. Talk it through together in the thread." : card.next_plan_id ? "There’s another way." : card.retrying ? "We’re finding another way." : "";
  const label = item.declined_at ? dayLabel(item.declined_at, input.now) : "";
  return {
    key: `${item.kind}:${item.plan_id}`,
    plan_id: item.plan_id,
    who: name,
    title: you ? "You can’t this time" : name ? `${firstName(name)} can’t this time` : item.title,
    body: [reason && `“${reason}”`, tail].filter(Boolean).join(" ") || sentence(item.summary),
    when: label ? { by: false, text: label } : null,
    covered: false,
    thanks: null,
  };
}

function cancelledNote(item: Extract<InboxItem, { kind: "plan_cancelled" }>, input: ForYouInput): ForYouNote {
  const name = input.people.find((person) => person.person_id === item.person_id)?.name ?? null;
  const label = item.cancelled_at ? dayLabel(item.cancelled_at, input.now) : "";
  return {
    key: `${item.kind}:${item.plan_id}`,
    plan_id: item.plan_id,
    who: name,
    title: item.person_id === input.viewerId ? "You cancelled this plan" : name ? `${firstName(name)} cancelled this plan` : "This plan was cancelled",
    body: item.event ? `${item.event} still needs someone.` : "",
    when: label ? { by: false, text: label } : null,
    covered: false,
    thanks: null,
  };
}

/** What the For you screen shows: open requests by earliest answer time, then what happened lately, in inbox order. */
export function buildForYou(input: ForYouInput): ForYou {
  const needs: { note: ForYouNote; closes: number; index: number }[] = [];
  const earlier: ForYouNote[] = [];
  const seen = new Set<string>();
  input.inbox.forEach((item, index) => {
    const key = `${item.kind}:${item.plan_id}`;
    if (seen.has(key)) return;
    if (item.kind === "approval_requested") {
      const closes = item.closes_at ? Date.parse(item.closes_at) : Number.NaN;
      needs.push({ note: needsNote(item, input.viewerId), closes: Number.isNaN(closes) ? Number.POSITIVE_INFINITY : closes, index });
    } else if (item.kind === "plan_applied") {
      earlier.push(appliedNote(item, input.viewerId, input.now));
    } else if (item.kind === "plan_cancelled") {
      earlier.push(cancelledNote(item, input));
    } else if (item.kind === "plan_declined") {
      const card = input.cards[item.plan_id];
      if (!card) return;
      earlier.push(declinedNote(item, card, input));
    } else return;
    seen.add(key);
  });
  needs.sort((a, b) => a.closes - b.closes || a.index - b.index);
  return { needs: needs.map((entry) => entry.note), earlier, count: needs.length };
}
