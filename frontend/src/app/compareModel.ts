import { planTitle, type GraphData, type RunDetail } from "./runModel";

export type ComparisonRun = RunDetail & { baseline_run_id?: string | null };
export type Rule = { id: string; label: string; ok: boolean; note?: string };
export type Side = {
  mode: "graph" | "baseline"; provider: string; model: string; changes: string[]; rules: Rule[];
  /** A baseline that answered with no changes at all. */
  nothing?: boolean;
} | { mode: "baseline"; missing: true };

const RULES = [
  ["double_booking", "No double booking"],
  ["unattended_dependent", "No child left alone"],
  ["fixed_moved", "Fixed plans stay put"],
  ["capability_missing", "Drivers can drive"],
  ["dependency_order", "Things happen in order"],
] as const;

/** The API decodes each persisted Change.to_value into the plan's changes array. */
export function compareModel(graph: RunDetail, baseline: RunDetail | null, household: GraphData): { sides: Side[] } {
  function side(run: RunDetail, mode: "graph" | "baseline"): Side {
    const plan = run.plans?.[0];
    return {
      mode, provider: run.provider ?? "Unknown provider", model: run.model ?? "Unknown model",
      ...(mode === "baseline" && !plan ? { nothing: true } : {}),
      changes: plan ? plan.changes.map((change) => planTitle({ ...plan, changes: [change] }, household)) : [],
      rules: plan ? RULES.map(([id, label]) => {
        const violations = plan.violations.filter((violation) => violation.rule === id);
        return { id, label, ok: violations.length === 0, ...(violations.length ? { note: violations.map((violation) => violation.message).join("; ") } : {}) };
      }) : [],
    };
  }
  return { sides: [baseline ? side(baseline, "baseline") : { mode: "baseline", missing: true }, side(graph, "graph")] };
}
