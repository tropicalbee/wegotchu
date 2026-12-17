"""Persist public run provenance in the household graph."""

import json
from contextvars import ContextVar
from datetime import UTC, datetime
from uuid import uuid4

from pydantic import BaseModel

reported_by: ContextVar[str | None] = ContextVar("reported_by", default=None)
retry_of: ContextVar[str | None] = ContextVar("retry_of", default=None)
WHY_REJECTED_QUERY = (
    "MATCH (:Run {id: $run})-[:PROPOSED]->(p:Plan)-[rf:REJECTED_FOR]->(:Person {id: $person}) "
    "RETURN p.id AS plan_id, p.score AS score, p.score_breakdown_json AS breakdown, "
    "rf.reason AS reason ORDER BY p.score"
)


async def link_comparison(household, graph_id: str, baseline_id: str) -> None:
    """Persist the relationship between a graph run and its flat-calendar comparison."""
    await household.write(
        "MATCH (graph:Run {id: $graph}), (baseline:Run {id: $baseline}) "
        "MERGE (graph)-[:COMPARED_WITH]->(baseline)",
        {"graph": graph_id, "baseline": baseline_id},
    )


async def mark_interrupted_runs(household) -> int:
    """After a restart, mark graph runs still marked running as interrupted; return how many."""
    match = "MATCH (r:Run {mode: 'graph', status: 'running'}) "
    count = (await household.read(match + "RETURN count(r) AS n"))[0]["n"]
    if count:
        await household.write(match + "SET r.status = 'interrupted'")
    return count


def _id():
    return uuid4().hex


async def write_run(
    household,
    result,
    *,
    text,
    trigger,
    messages,
    plans,
    provider,
    model,
    originals=None,
    trigger_version=None,
    status: str | None = None,
):
    """Persist a run.

    ``originals`` maps plan id to the commitment rows (version, owner, times) the plan was
    built on, and ``trigger_version`` is the disrupted commitment's version at match time.
    Both are captured while the coordinator works, so an edit made before this write is
    still caught by the apply-time version check. Without them the current rows are read.
    """
    now = datetime.now(UTC).isoformat()
    disruption_id = _id()
    statements = [
        (
            (
                "CREATE (d:Disruption {id: $disruption_id, text: $text, reported_by: $reported_by, created_at: datetime($now)}) "
                "CREATE (r:Run {id: $run_id, mode: $mode, started_at: datetime($now), llm_provider: $provider, llm_model: $model, status: $status}) "
                "CREATE (r)-[:TRIGGERED_BY]->(d) "
                "WITH d MATCH (c:Commitment {id: $commitment_id}) "
                "CREATE (d)-[:AFFECTS {kind: $kind, new_start: $new_start, new_end: $new_end, version: coalesce($trigger_version, c.version)}]->(c)"
            ),
            {
                "disruption_id": disruption_id,
                "text": text,
                "reported_by": reported_by.get(),
                "now": now,
                "run_id": result.run_id,
                "mode": result.mode,
                "status": status,
                "provider": provider,
                "model": model,
                "commitment_id": result.match.commitment_id,
                "trigger_version": trigger_version,
                "kind": trigger.kind,
                "new_start": trigger.new_start.isoformat() if trigger.new_start else None,
                "new_end": trigger.new_end.isoformat() if trigger.new_end else None,
            },
        ),
        (
            (
                "UNWIND $rows AS row MATCH (r:Run {id: $run_id}), (c:Commitment {id: row.id}) "
                "CREATE (r)-[:BROKE {hop: row.hop, reason: row.reason}]->(c)"
            ),
            {
                "run_id": result.run_id,
                "rows": [
                    {"id": b.commitment_id, "hop": b.hop, "reason": b.reason} for b in result.breaks
                ],
            },
        ),
    ]
    for msg in messages:
        msg_id = _id()
        params = {
            "id": msg_id,
            "run_id": result.run_id,
            "ts": msg["ts"],
            "from_agent": msg.get("from_agent", "coordinator"),
            "to_agent": msg.get("to_agent", "coordinator"),
            "kind": msg.get("kind", "info"),
            "public_text": msg.get("public_text", ""),
        }
        statements.append(
            (
                "MATCH (r:Run {id: $run_id}) CREATE (m:Message {id: $id, ts: datetime($ts), from_agent: $from_agent, to_agent: $to_agent, kind: $kind, public_text: $public_text}) CREATE (r)-[:HAS_MESSAGE]->(m)",
                params,
            )
        )
        if msg.get("commitment_id"):
            statements.append(
                (
                    "MATCH (m:Message {id: $id}), (c:Commitment {id: $commitment_id}) CREATE (m)-[:ABOUT]->(c)",
                    {"id": msg_id, "commitment_id": msg["commitment_id"]},
                )
            )
        if "tool" in msg:
            statements.append(
                (
                    "MATCH (r:Run {id: $run_id}), (m:Message {id: $id}) CREATE (r)-[:CALLED {step: $step, tool: $tool, args_json: $args_json, ok: $ok}]->(m)",
                    {
                        "run_id": result.run_id,
                        "id": msg_id,
                        "step": msg["step"],
                        "tool": msg["tool"],
                        "args_json": json.dumps(msg["args"], sort_keys=True),
                        "ok": msg["ok"],
                    },
                )
            )
    for plan in plans:
        statements.append(
            (
                "MATCH (r:Run {id: $run_id}) CREATE (p:Plan {id: $id, score: $score, score_breakdown_json: $breakdown, valid: $valid, rejected_for: $rejected_for}) CREATE (r)-[:PROPOSED]->(p)",
                {
                    "run_id": result.run_id,
                    "id": plan.plan_id,
                    "score": plan.score.total,
                    "breakdown": plan.score.model_dump_json(),
                    "valid": plan.sandbox.valid and plan.score.valid,
                    "rejected_for": plan.rejected_for,
                },
            )
        )
        for change in plan.changes:
            original = (originals or {}).get(plan.plan_id, {}).get(change.commitment_id)
            if original is None:
                rows = await household.read(
                    "MATCH (c:Commitment {id: $id}) RETURN c.version AS version, c.owner_id AS owner_id, c.start AS start, c.end AS end",
                    {"id": change.commitment_id},
                )
                original = rows[0] if rows else {}
            statements.append(
                (
                    "MATCH (p:Plan {id: $plan_id}) CREATE (c:Change {id: $id, kind: $kind, commitment_id: $commitment_id, from_value: $from_value, to_value: $to_value, version: $version}) CREATE (p)-[:HAS_CHANGE]->(c)",
                    {
                        "plan_id": plan.plan_id,
                        "id": _id(),
                        "kind": change.kind,
                        "commitment_id": change.commitment_id,
                        "from_value": json.dumps(original, default=str),
                        "to_value": change.model_dump_json(),
                        "version": original.get("version"),
                    },
                )
            )
        for violation in plan.sandbox.violations:
            statements.append(
                (
                    "MATCH (p:Plan {id: $id}) CREATE (v:Violation {rule: $rule, message: $message}) CREATE (p)-[:VIOLATES]->(v)",
                    {"id": plan.plan_id, "rule": violation.rule, "message": violation.message},
                )
            )
        person = next((c.to_person_id for c in plan.changes if c.kind == "reassign"), None)
        if plan.rejected_for and person:
            statements.append(
                (
                    "MATCH (p:Plan {id: $id}), (person:Person {id: $person}) CREATE (p)-[:REJECTED_FOR {reason: $reason}]->(person)",
                    {"id": plan.plan_id, "person": person, "reason": plan.rejected_for},
                )
            )
    if result.plans:
        winner = result.plans[0]
        for other in plans:
            if other.plan_id != winner.plan_id:
                statements.append(
                    (
                        "MATCH (a:Plan {id: $winner}), (b:Plan {id: $other}) CREATE (a)-[:CHOSEN_OVER {score_gap: $gap}]->(b)",
                        {
                            "winner": winner.plan_id,
                            "other": other.plan_id,
                            "gap": other.score.total - winner.score.total,
                        },
                    )
                )
    if retry_of.get() is not None:
        statements.append(
            (
                "MATCH (new:Run {id: $new}), (old:Run {id: $old}) MERGE (new)-[:RETRY_OF]->(old)",
                {"new": result.run_id, "old": retry_of.get()},
            )
        )
    await household.transaction(statements)


class WhyAnswer(BaseModel):
    path_text: str
    rows: list[dict]


async def _reassign_title(household, plan_id: str, person_id: str) -> str | None:
    """Title of the commitment a plan hands to this person, if any."""
    rows = await household.read(
        "MATCH (:Plan {id: $id})-[:HAS_CHANGE]->(ch:Change {kind: 'reassign'}) "
        "OPTIONAL MATCH (live:Commitment {id: ch.commitment_id}) "
        "OPTIONAL MATCH (gone:RemovedCommitment {id: ch.commitment_id}) "
        "WITH ch, coalesce(live, gone) AS c WHERE c IS NOT NULL "
        "RETURN c.title AS title, ch.to_value AS to_value",
        {"id": plan_id},
    )
    for row in rows:
        if json.loads(row["to_value"]).get("to_person_id") == person_id:
            return row["title"]
    return None


async def why_not(household, run_id: str, person_id: str) -> WhyAnswer:
    """Explain, from the stored graph, why plans involving a person lost."""
    people = await household.read(
        "MATCH (p:Person {id: $id}) RETURN p.name AS name", {"id": person_id}
    )
    name = people[0]["name"] if people else person_id
    rejected = await household.read(
        WHY_REJECTED_QUERY,
        {"run": run_id, "person": person_id},
    )
    rows = []
    sentences = []
    for plan in rejected:
        violations = await household.read(
            "MATCH (:Plan {id: $id})-[:VIOLATES]->(v:Violation) "
            "RETURN v.rule AS rule, v.message AS message ORDER BY v.rule, v.message",
            {"id": plan["plan_id"]},
        )
        gap = await household.read(
            "MATCH (:Plan)-[c:CHOSEN_OVER]->(:Plan {id: $id}) RETURN c.score_gap AS gap",
            {"id": plan["plan_id"]},
        )
        label = json.loads(plan["breakdown"]).get("fairness_label")
        title = await _reassign_title(household, plan["plan_id"], person_id)
        row = {
            "plan_id": plan["plan_id"],
            "reason": plan["reason"],
            "score": plan["score"],
            "fairness_label": label,
            "violations": violations,
            "score_gap": gap[0]["gap"] if gap else None,
        }
        rows.append(row)
        subject = f"have {name} cover {title}" if title else f"involve {name}"
        text = f"The plan to {subject} was rejected: {plan['reason']}"
        if plan["reason"] == "fairness" and label:
            text += f" ({label})"
        for violation in violations:
            text += f", {violation['rule']}: {violation['message']}"
        text += "."
        if row["score_gap"] is not None:
            text += f" The chosen plan scored {row['score_gap']:.1f} lower (better)."
        sentences.append(text)
    if sentences:
        return WhyAnswer(path_text=" ".join(sentences), rows=rows)
    involved = await household.read(
        "MATCH (:Run {id: $run})-[:PROPOSED]->(p:Plan)-[:HAS_CHANGE]->(ch:Change) "
        "RETURN p.id AS plan_id, ch.to_value AS to_value, ch.from_value AS from_value",
        {"run": run_id},
    )
    plans = sorted(
        {
            r["plan_id"]
            for r in involved
            if json.loads(r["to_value"]).get("to_person_id") == person_id
            or json.loads(r["from_value"] or "{}").get("owner_id") == person_id
        }
    )
    if plans:
        rows = [{"plan_id": pid} for pid in plans]
        return WhyAnswer(
            path_text=f"No plan was rejected for {name}; {name} is part of the proposed plan(s).",
            rows=rows,
        )
    return WhyAnswer(path_text=f"No plan in this run involved {name}.", rows=[])
