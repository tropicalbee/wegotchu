"""Retire commitments without erasing the decisions that mention them.

A removed commitment keeps its node, relabelled ``RemovedCommitment``, so the run's
``BROKE``, the disruption's ``AFFECTS`` and a message's ``ABOUT`` edge still resolve.
Every live edge is deleted and the label ``Commitment`` is gone, so no live query reaches it.
"""

from collections.abc import Sequence
from datetime import datetime

LIVE_EDGES = (
    "MATCH (c:Commitment) WHERE c.id IN $ids "
    "MATCH (c)-[r:ATTENDS|AT|REQUIRES|FOR|DEPENDS_ON]-() DELETE r"
)
# The id may have been removed before and come back: the old tombstone's history moves to the
# commitment about to be retired, so one id never has two tombstones.
_OLD = "MATCH (old:RemovedCommitment) WHERE old.id IN $ids MATCH (new:Commitment {id: old.id}) "
MOVE_HISTORY = (
    _OLD + "MATCH (x)-[r:BROKE]->(old) CREATE (x)-[:BROKE {hop: r.hop, reason: r.reason}]->(new)",
    _OLD + "MATCH (x)-[r:AFFECTS]->(old) CREATE (x)-[:AFFECTS {kind: r.kind, "
    "new_start: r.new_start, new_end: r.new_end, version: r.version}]->(new)",
    _OLD + "MATCH (x)-[:ABOUT]->(old) CREATE (x)-[:ABOUT]->(new)",
    _OLD + "DETACH DELETE old",
)
RETIRE = (
    "MATCH (c:Commitment) WHERE c.id IN $ids "
    "REMOVE c:Commitment SET c:RemovedCommitment, c.removed_at = datetime($now), "
    "c.removed_by_plan = $plan, c.emb = NULL"
)


def tombstone_statements(
    ids: Sequence[str], now: datetime, plan_id: str | None = None
) -> list[tuple[str, dict]]:
    """Cypher for the caller's own transaction; empty ``ids`` gives no statements."""
    if not ids:
        return []
    ids = sorted(set(ids))
    return [
        (LIVE_EDGES, {"ids": ids}),
        *((cypher, {"ids": ids}) for cypher in MOVE_HISTORY),
        (RETIRE, {"ids": ids, "now": now.isoformat(), "plan": plan_id}),
    ]


__all__ = ["tombstone_statements"]
