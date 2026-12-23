// Pure readers over GET /household/graph and GET /runs/{id}. The laptop views (graph pane, Fixes, one fix)
// draw from these, so nothing about a family or a scenario is written into a screen.

export type GraphData = {
  nodes: { data: Record<string, unknown> & { id: string; type: string } }[];
  edges: { data: { source: string; target: string; type: string; capability?: string | null } }[];
};

export type Change = { kind: "reassign" | "move" | "drop"; commitment_id: string; new_start: string | null; new_end: string | null; to_person_id: string | null };
export type PlanRow = {
  plan_id: string; score: number; valid: boolean; applied: boolean;
  changes: Change[]; violations: { rule: string; message: string }[];
  rejected_for: "fairness" | "invalid" | "declined" | null; rejected_person: string | null;
  approvals: { person_id: string; decision: string }[]; affected_people: string[];
  last_resort?: boolean;
};
export type RunMessage = { id: string; ts: string; from_agent: string; to_agent: string; kind: string; public_text: string; commitment_id: string | null };
export type RunDetail = {
  run_id: string; status: string; mode?: string; provider?: string | null; model?: string | null; started_at?: string;
  disruption?: { text: string; kind: string | null; new_start: string | null; new_end: string | null; commitment_id: string; title: string } | null;
  breaks?: { commitment_id: string; title: string; hop: number; reason: string }[];
  messages?: RunMessage[];
  plans?: PlanRow[];
};

export type Person = { id: string; name: string; is_dependent: boolean };
export type Commitment = { id: string; title: string; start: string; end: string; owner_id: string };

/** "2026-12-15T17:30:00-08:00" reads 17:30: stored times already carry the household's own offset. */
export const clock = (iso: string | null | undefined) => (iso && iso.length >= 16 ? iso.slice(11, 16) : "");
/** The household's own wall-clock day, read from the ISO date so the viewer's zone cannot shift it. */
export const dayLabel = (iso: string) => new Date(`${iso.slice(0, 10)}T12:00:00Z`).toLocaleDateString("en-GB", { weekday: "short", day: "numeric", month: "short", timeZone: "UTC" });
export const dayOf = (iso: string | null | undefined) => (iso ? iso.slice(0, 10) : "");

export function people(graph: GraphData): Person[] {
  return graph.nodes
    .filter((node) => node.data.type === "Person")
    .map(({ data }) => ({ id: data.id, name: String(data.name ?? data.id), is_dependent: Boolean(data.is_dependent) }));
}

export function commitments(graph: GraphData): Map<string, Commitment> {
  const found = new Map<string, Commitment>();
  for (const { data } of graph.nodes) {
    if (data.type !== "Commitment") continue;
    found.set(data.id, { id: data.id, title: String(data.title ?? "Busy"), start: String(data.start ?? ""), end: String(data.end ?? ""), owner_id: String(data.owner_id ?? "") });
  }
  return found;
}

function targets(graph: GraphData, type: string, source: string): string[] {
  return graph.edges.filter((edge) => edge.data.type === type && edge.data.source === source).map((edge) => edge.data.target);
}

/** Who a commitment is for (a dependent, or someone who needs a ride) and who fulfils it now. */
export function careOf(graph: GraphData, commitmentId: string) {
  return { for: targets(graph, "FOR", commitmentId)[0] ?? null, by: targets(graph, "REQUIRES", commitmentId)[0] ?? null };
}

/** The plan that stands for the run: the applied one, else the best valid plan nobody turned down. */
export function chosenPlan(detail: RunDetail | null | undefined): PlanRow | null {
  const plans = detail?.plans ?? [];
  return plans.find((plan) => plan.applied) ?? plans.find((plan) => plan.valid && !plan.rejected_for) ?? null;
}

export function nameOf(list: Person[], id: string | null | undefined) {
  if (!id) return "";
  return list.find((person) => person.id === id)?.name ?? id.charAt(0).toUpperCase() + id.slice(1);
}

/** A plan in words, from its changes: "School pickup to Nikhil, Swim class to 16:30". */
export function planTitle(plan: PlanRow, graph: GraphData): string {
  const list = people(graph);
  const known = commitments(graph);
  const parts = plan.changes.map((change) => {
    const commitment = known.get(change.commitment_id);
    const title = commitment?.title ?? "A plan";
    if (change.kind === "reassign") return `${title} to ${nameOf(list, change.to_person_id)}`;
    if (change.kind === "move") return `${title} to ${clock(change.new_start)}`;
    return `${nameOf(list, commitment?.owner_id)} skips ${title}`;
  });
  return parts.join(", ") || "No change";
}

/** Why a plan won or lost, in the words a family member would use. */
export function planVerdict(plan: PlanRow, chosen: PlanRow | null, list: Person[]): { text: string; ok: boolean } {
  if (plan.last_resort && plan.valid && !plan.rejected_for) return { text: "Last resort", ok: true };
  if (plan.applied) return { text: "Applied", ok: true };
  if (plan.rejected_for === "fairness") return { text: `Unfair: leans on ${nameOf(list, plan.rejected_person)} again`, ok: false };
  if (plan.rejected_for === "declined") return { text: `Declined by ${nameOf(list, plan.rejected_person)}`, ok: false };
  if (!plan.valid || plan.rejected_for === "invalid") return { text: plan.violations[0]?.message ?? "Breaks a rule", ok: false };
  if (chosen && plan.plan_id === chosen.plan_id) return { text: "Chosen", ok: true };
  return { text: "Scored lower", ok: false };
}

export type PaneEdge = {
  key: string; from: string; to: string; label: string; commitmentId: string;
  state: "broken" | "fixed" | "planned" | "normal"; hop: number | null;
};

/**
 * Person-to-person links for one day: a commitment's REQUIRES person joined to its FOR person, labelled with
 * the commitment and its time. A run's breaks draw broken (hop kept). An open plan keeps the broken link and
 * adds the proposed one to the new person; once applied the graph already holds the new link, drawn fixed.
 * One link per pair, the most telling state winning.
 */
export function paneEdges(graph: GraphData, detail: RunDetail | null | undefined, day: string): PaneEdge[] {
  const known = commitments(graph);
  const broken = new Map((detail?.breaks ?? []).map((b) => [b.commitment_id, b.hop]));
  const plan = chosenPlan(detail);
  const changes = new Map((plan?.changes ?? []).map((change) => [change.commitment_id, change]));
  const rank = { fixed: 3, broken: 2, planned: 1, normal: 0 } as const;
  const byPair = new Map<string, PaneEdge>();
  const keep = (edge: PaneEdge) => {
    const held = byPair.get(edge.key);
    if (!held || rank[edge.state] > rank[held.state]) byPair.set(edge.key, edge);
  };
  for (const commitment of known.values()) {
    if (day && dayOf(commitment.start) !== day) continue;
    const care = careOf(graph, commitment.id);
    if (!care.for || !care.by || care.for === care.by) continue;
    const change = changes.get(commitment.id);
    const hop = broken.get(commitment.id) ?? null;
    const label = `${commitment.title} ${clock(change?.new_start ?? commitment.start)}`.trim();
    if (change && plan?.applied) {
      keep({ key: `${care.by}->${care.for}`, from: care.by, to: care.for, commitmentId: commitment.id, label, state: "fixed", hop });
      continue;
    }
    const handedOver = change?.kind === "reassign" && change.to_person_id && change.to_person_id !== care.by;
    const state: PaneEdge["state"] = hop !== null || handedOver ? "broken" : change ? "planned" : "normal";
    keep({ key: `${care.by}->${care.for}`, from: care.by, to: care.for, commitmentId: commitment.id, label: `${commitment.title} ${clock(commitment.start)}`.trim(), state, hop: hop ?? (handedOver ? 1 : null) });
    if (handedOver) {
      keep({ key: `${change.to_person_id}->${care.for}`, from: change.to_person_id!, to: care.for, commitmentId: commitment.id, label, state: "planned", hop: null });
    }
  }
  return [...byPair.values()];
}

/** The day a run is about: its first break, else its disruption, else the first commitment on record. */
export function runDay(graph: GraphData, detail: RunDetail | null | undefined): string {
  const known = commitments(graph);
  const first = detail?.breaks?.[0]?.commitment_id ?? detail?.disruption?.commitment_id;
  const at = first ? known.get(first)?.start : undefined;
  if (at) return dayOf(at);
  const starts = [...known.values()].map((c) => c.start).filter(Boolean).sort();
  return dayOf(starts[0]);
}

const REASONS: Record<string, string> = {
  time_conflict: "clashes with the new times",
  unattended_dependent: "no one would be there",
  dependency_broken: "depends on a plan that changed",
  unfulfilled_requirement: "no one is free who can do it",
  needs_cover: "someone else has to take it",
};

/** A cascade reason code in words; unknown codes still read as words. */
export const reasonText = (reason: string) => REASONS[reason] ?? reason.replace(/_/g, " ");

/** One line per broken commitment and hop, its reasons joined: the cascade can find one break two ways. */
export function breakLines(detail: RunDetail | null | undefined) {
  const lines = new Map<string, { commitment_id: string; title: string; hop: number; reasons: string[] }>();
  for (const b of detail?.breaks ?? []) {
    const key = `${b.commitment_id}|${b.hop}`;
    const line = lines.get(key) ?? { commitment_id: b.commitment_id, title: b.title, hop: b.hop, reasons: [] };
    const text = reasonText(b.reason);
    if (!line.reasons.includes(text)) line.reasons.push(text);
    lines.set(key, line);
  }
  return [...lines.values()];
}
