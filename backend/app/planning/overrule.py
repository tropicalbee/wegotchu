"""Validate and persist a member's overrule before a retry run starts."""

import json
from dataclasses import dataclass
from datetime import UTC, datetime
from uuid import uuid4

from ..graph.actor import GuardFailed


class OverruleError(ValueError):
    def __init__(self, status: int, detail: str):
        super().__init__(detail)
        self.status = status


@dataclass(frozen=True)
class OverruleTarget:
    run_id: str
    message_id: str
    person_id: str
    commitment_id: str
    text: str
    reported_by: str | None


async def load_target(household, run_id: str, message_id: str, person_id: str) -> OverruleTarget:
    rows = await household.read(
        "MATCH (r:Run {id: $run})-[:HAS_MESSAGE]->(m:Message {id: $message}) "
        "MATCH (r)-[:TRIGGERED_BY]->(d:Disruption) "
        "OPTIONAL MATCH (m)-[:ABOUT]->(c) WHERE c:Commitment OR c:RemovedCommitment "
        "RETURN m.from_agent AS agent, m.kind AS kind, c.id AS commitment_id, "
        "c:RemovedCommitment AS removed, d.text AS text, d.reported_by AS reported_by",
        {"run": run_id, "message": message_id},
    )
    if not rows:
        raise OverruleError(404, "unknown run or message")
    row = rows[0]
    if row["agent"] != person_id:
        raise OverruleError(403, "only your own agent can be overruled")
    if row["kind"] not in ("accept", "counter") or not row["commitment_id"]:
        raise OverruleError(422, "only an acceptance or counter can be overruled")
    if row["removed"]:
        raise OverruleError(409, "That plan is no longer on the calendar.")
    return OverruleTarget(
        run_id, message_id, person_id, row["commitment_id"], row["text"], row["reported_by"]
    )


async def record_overrule(household, target: OverruleTarget) -> str:
    overrule_id = uuid4().hex
    params = {
        "run": target.run_id,
        "message": target.message_id,
        "person": target.person_id,
        "id": overrule_id,
        "now": datetime.now(UTC).isoformat(),
    }
    try:
        await household.transaction(
            [
                (
                    (
                        "MATCH (r:Run {id: $run}) OPTIONAL MATCH (r)-[:PROPOSED]->(p:Plan) "
                        "WITH r, sum(CASE WHEN p.applied = true THEN 1 ELSE 0 END) AS applied "
                        "WHERE applied = 0 RETURN r.id AS id"
                    ),
                    params,
                ),
                (
                    (
                        "MATCH (r:Run {id: $run}) "
                        "CREATE (o:Overrule {id: $id, person_id: $person, message_id: $message, ts: datetime($now)}) "
                        "CREATE (r)-[:OVERRULED]->(o)"
                    ),
                    params,
                ),
                (
                    (
                        "MATCH (:Run {id: $run})-[:PROPOSED]->(p:Plan), (person:Person {id: $person}) "
                        "WHERE coalesce(p.applied, false) = false "
                        "SET p.rejected_for = 'declined' "
                        "MERGE (p)-[:REJECTED_FOR {reason: 'declined'}]->(person)"
                    ),
                    params,
                ),
            ],
            guards={0: 1},
        )
    except GuardFailed as exc:
        raise OverruleError(409, "run already has an applied plan") from exc
    return overrule_id


@dataclass(frozen=True)
class DeclineTarget:
    run_id: str
    person_id: str
    commitment_ids: frozenset[str]
    text: str
    reported_by: str | None
    reason: str | None


def commitments_of(person_id: str, changes: list[dict]) -> frozenset[str]:
    """The changed commitments the person owns now or would own after the plan."""
    ids = {
        item["commitment_id"]
        for item in changes
        if item["original"].get("owner_id") == person_id
        or item["change"].get("to_person_id") == person_id
    }
    return frozenset(ids)


def decline_commitments(person_id: str, changes: list[dict]) -> frozenset[str]:
    """What a decline rules out: the person's own commitments in the plan. Someone who only
    relies on the plan (owns nothing it changes) rules out every commitment it changes."""
    return commitments_of(person_id, changes) or frozenset(
        item["commitment_id"] for item in changes
    )


def plan_involves(person_id: str, declined: list[dict], other: list[dict]) -> bool:
    """Whether ``other`` asks of the person what the declined plan asked (see decline_commitments)."""
    ruled_out = decline_commitments(person_id, declined)
    if commitments_of(person_id, declined):
        return bool(commitments_of(person_id, other) & ruled_out)
    return bool({item["commitment_id"] for item in other} & ruled_out)


async def plan_changes(household, plan_id: str) -> list[dict]:
    rows = await household.read(
        "MATCH (:Plan {id: $id})-[:HAS_CHANGE]->(c:Change) "
        "RETURN c.commitment_id AS commitment_id, c.from_value AS from_value, "
        "c.to_value AS to_value ORDER BY c.id",
        {"id": plan_id},
    )
    return [
        {
            "commitment_id": row["commitment_id"],
            "original": json.loads(row["from_value"] or "{}"),
            "change": json.loads(row["to_value"] or "{}"),
        }
        for row in rows
    ]


async def record_decline_overrule(
    household, run_id: str, person_id: str, plan_id: str, reason: str | None
) -> DeclineTarget:
    """Record that a person declined a plan so the run can be asked again without it.

    Any other unapplied plan of the run that gives the person one of the same commitments is
    marked declined. Plans that do not involve those commitments stay open. The declined plan is
    left as it is: its decline is its state, and the person may still change their vote.
    """
    plans = await household.read(
        "MATCH (r:Run {id: $run})-[:PROPOSED]->(p:Plan {id: $plan}) "
        "MATCH (r)-[:TRIGGERED_BY]->(d:Disruption) "
        "RETURN d.text AS text, d.reported_by AS reported_by",
        {"run": run_id, "plan": plan_id},
    )
    if not plans:
        raise OverruleError(404, "unknown run or plan")
    declined_changes = await plan_changes(household, plan_id)
    commitment_ids = decline_commitments(person_id, declined_changes)
    siblings = await household.read(
        "MATCH (:Run {id: $run})-[:PROPOSED]->(p:Plan) WHERE coalesce(p.applied, false) = false "
        "RETURN p.id AS id",
        {"run": run_id},
    )
    # The declined plan itself keeps its decline as its state, so the person can still change their
    # vote (ADR-023 rule 6); the other plans that ask the same of them are closed to everyone.
    marked = []
    for sibling in siblings:
        if sibling["id"] != plan_id and plan_involves(
            person_id, declined_changes, await plan_changes(household, sibling["id"])
        ):
            marked.append(sibling["id"])
    params = {
        "run": run_id,
        "person": person_id,
        "id": uuid4().hex,
        "plan": plan_id,
        "plans": marked,
        "ids": json.dumps(sorted(commitment_ids)),
        "reason": reason or "",
        "now": datetime.now(UTC).isoformat(),
    }
    try:
        await household.transaction(
            [
                (
                    (
                        "MATCH (r:Run {id: $run}) OPTIONAL MATCH (r)-[:PROPOSED]->(p:Plan) "
                        "WITH r, sum(CASE WHEN p.applied = true THEN 1 ELSE 0 END) AS applied "
                        "WHERE applied = 0 RETURN r.id AS id"
                    ),
                    params,
                ),
                (
                    (
                        "MATCH (r:Run {id: $run}) "
                        "CREATE (o:Overrule {id: $id, person_id: $person, plan_id: $plan, "
                        "commitment_ids_json: $ids, reason: $reason, ts: datetime($now)}) "
                        "CREATE (r)-[:OVERRULED]->(o)"
                    ),
                    params,
                ),
                (
                    (
                        "MATCH (p:Plan), (person:Person {id: $person}) "
                        "WHERE p.id IN $plans AND coalesce(p.applied, false) = false "
                        "SET p.rejected_for = 'declined' "
                        "MERGE (p)-[:REJECTED_FOR {reason: 'declined'}]->(person)"
                    ),
                    params,
                ),
            ],
            guards={0: 1},
        )
    except GuardFailed as exc:
        raise OverruleError(409, "run already has an applied plan") from exc
    return DeclineTarget(
        run_id,
        person_id,
        commitment_ids,
        plans[0]["text"],
        plans[0]["reported_by"],
        reason or None,
    )
