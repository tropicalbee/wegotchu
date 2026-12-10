// The seed household's demo run (AGENTS.md section 8), replayed on the landing page.
// `at` is the beat on which a piece appears; the last beat is the finished run.

export type LogLine = {
  at: number;
  t: string;
  who: string;
  text: string;
  fixed?: boolean;
};

export const BEATS = {
  disruption: 1,
  pickup: 2,
  clinic: 3,
  agents: 4,
  plan: 11,
  route: 12,
  fixed: 13,
} as const;

export const LAST_BEAT = BEATS.fixed;

const TYPE_MS_PER_CHAR = 22;

/** How long a beat lasts: a log line gets time to type itself out. */
export function beatMs(beat: number) {
  const line = LOG.find((l) => l.at === beat);
  return line ? Math.max(700, line.text.length * TYPE_MS_PER_CHAR + 260) : 420;
}

export const TYPE_MS = TYPE_MS_PER_CHAR;

export const LOG: LogLine[] = [
  { at: 4, t: "+0.3s", who: "match", text: "Weekly sync (Sarah) now ends 18:30" },
  { at: 5, t: "+0.6s", who: "cascade", text: "Sophie's 17:30 pickup has no driver" },
  { at: 6, t: "+1.1s", who: "william", text: "Could go, but Ellie can't drive to her 17:00 clinic" },
  { at: 7, t: "+1.5s", who: "emma", text: "Free, but covered 3 of the last 4. Skipped for fairness" },
  { at: 8, t: "+2.0s", who: "ellie", text: "COUNTER: the clinic offered 16:30" },
  { at: 9, t: "+2.4s", who: "sandbox", text: "4 of 4 rules pass" },
  { at: 10, t: "+2.6s", who: "plan", text: "William drives Ellie, then Sophie", fixed: true },
];

export const ROUTE = [
  { time: "16:15", text: "William drives Ellie from home", note: "15 min" },
  { time: "16:30", text: "Ellie's clinic, moved up from 17:00", note: "" },
  { time: "17:15", text: "William drives from the clinic to school", note: "10 min" },
  { time: "17:30", text: "Sophie is picked up", note: "on time" },
];

export const WHY = {
  william: "Taking the pickup at 17:30 leaves Ellie without a ride to her 17:00 clinic. She can't drive.",
  emma: "Emma covered 3 of the last 4 disruptions. The plan that leans on her again was rejected for fairness.",
} as const;
