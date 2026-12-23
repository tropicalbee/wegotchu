import type { Card } from "./threadModel";

type Common = { run_id: string; plan_id: string; reporter_id: string | null; reporter_name: string | null; title: string; summary: string; mine: string | null };
export type InboxItem =
  | (Common & { kind: "approval_requested"; created_at: string; closes_at?: string | null })
  | (Common & { kind: "plan_applied"; applied_at: string; taker_id: string | null; taker_name: string | null })
  | (Common & { kind: "plan_declined"; person_id: string; declined_at: string | null });
export type Inbox = { items: InboxItem[]; running_run_id: string | null };
export type ForYouNote = {
  key: string;
  plan_id: string;
  /** Name for the face; null draws "?". */
  who: string | null;
  title: string;
  body: string;
  /** `by` renders "by <time>"; text is "HH:MM" or a day label. */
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

const COVERED = " is covered";
const WEEKDAYS = ["Sun", "Mon", "Tue", "Wed", "Thu", "Fri", "Sat"];
const MONTHS = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"];
const DAY_MS = 86_400_000;

const lowerFirst = (text: string) => text.charAt(0).toLowerCase() + text.slice(1);
const sentence = (text: string) => (text ? `${text}.` : "");
const firstName = (name: string) => name.trim().split(/\s+/)[0] ?? name;
// The backend already sends household time, so the clock is read off the string, never through Date.
const clock = (iso: string | null | undefined) => (iso && /^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}/.test(iso) ? iso.slice(11, 16) : null);

/** Today, Yesterday, a weekday within the week, else "9 Dec"; compared at the string's own offset, not the machine's. */
export function dayLabel(iso: string, now: Date): string {
  const match = /^(\d{4})-(\d{2})-(\d{2})T[\d:.]+(Z|[+-]\d{2}:\d{2})$/.exec(iso ?? "");
  if (!match || Number.isNaN(now.getTime())) return "";
  const [, year, month, day, zone] = match;
  const offset = zone === "Z" ? 0 : (zone[0] === "-" ? -1 : 1) * (Number(zone.slice(1, 3)) * 60 + Number(zone.slice(4, 6)));
  const local = new Date(now.getTime() + offset * 60_000);
  const today = Date.UTC(local.getUTCFullYear(), local.getUTCMonth(), local.getUTCDate());
  const then = Date.UTC(Number(year), Number(month) - 1, Number(day));
  const days = Math.round((today - then) / DAY_MS);
  if (days === 0) return "Today";
  if (days === 1) return "Yesterday";
  if (days > 1 && days < 7) return WEEKDAYS[new Date(then).getUTCDay()];
  return `${Number(day)} ${MONTHS[Number(month) - 1]}`;
}

function needsNote(item: Extract<InboxItem, { kind: "approval_requested" }>, viewerId: string): ForYouNote {
  const asker = item.reporter_id && item.reporter_id !== viewerId ? item.reporter_name : null;
  const by = clock(item.closes_at);
  return {
    key: `${item.kind}:${item.plan_id}`,
    plan_id: item.plan_id,
    who: item.reporter_name,
    title: asker ? `${firstName(asker)} could use a hand` : item.title,
    // The backend joins several changes with ". ", which cannot follow "Can you".
    body: !item.mine ? sentence(item.summary) : item.mine.includes(". ") ? `Could you help? ${item.mine}.` : `Can you ${lowerFirst(item.mine)}?`,
    when: by ? { by: true, text: by } : null,
    covered: false,
    thanks: null,
  };
}

function appliedNote(item: Extract<InboxItem, { kind: "plan_applied" }>, viewerId: string, now: Date): ForYouNote {
  const label = dayLabel(item.applied_at, now);
  const commitment = item.title.endsWith(COVERED) ? item.title.slice(0, -COVERED.length) : null;
  const thanks = item.taker_id && item.taker_name && item.taker_id !== viewerId
    ? commitment ? `Thank you for taking ${commitment}, ${item.taker_name}` : `Thank you, ${item.taker_name}`
    : null;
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
  const tail = card.gave_up ? "Nothing else fits yet. Talk it through together in the thread." : card.next_plan_id ? "There’s another way." : card.retrying ? "We’re finding another way." : "";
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
    } else {
      const card = input.cards[item.plan_id];
      if (!card) return;
      earlier.push(declinedNote(item, card, input));
    }
    seen.add(key);
  });
  needs.sort((a, b) => a.closes - b.closes || a.index - b.index);
  return { needs: needs.map((entry) => entry.note), earlier, count: needs.length };
}
