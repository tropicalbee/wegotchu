"""Validate and persist a member's overrule before a retry run starts."""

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
        "OPTIONAL MATCH (m)-[:ABOUT]->(c:Commitment) "
        "RETURN m.from_agent AS agent, m.kind AS kind, c.id AS commitment_id, "
        "d.text AS text, d.reported_by AS reported_by",
        {"run": run_id, "message": message_id},
    )
    if not rows:
        raise OverruleError(404, "unknown run or message")
    row = rows[0]
    if row["agent"] != person_id:
        raise OverruleError(403, "only your own agent can be overruled")
    if row["kind"] not in ("accept", "counter") or not row["commitment_id"]:
        raise OverruleError(422, "only an acceptance or counter can be overruled")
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
