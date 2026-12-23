"""Read a household subgraph and validate a plan in an isolated memory store."""

import asyncio
from datetime import date, datetime
from pathlib import Path

import relate

from ..config import UNKNOWN_TRAVEL_MINUTES
from .models import PlanChange, SandboxResult, Subgraph, Violation

RULES = Path(__file__).resolve().parents[3] / "queries" / "validate"


def _iso(value):
    return value.isoformat() if hasattr(value, "isoformat") else str(value)


def apply_trigger(
    subgraph: Subgraph,
    commitment_id: str,
    *,
    kind: str,
    new_start: datetime | None = None,
    new_end: datetime | None = None,
) -> Subgraph:
    """Copy the graph with the disruption applied before judging plan flexibility."""
    baseline = subgraph.model_copy(deep=True)
    for row in baseline.commitments:
        if row["id"] == commitment_id:
            if new_start:
                row["start"] = new_start.isoformat()
            if new_end:
                row["end"] = new_end.isoformat()
    if kind in ("drop", "cancel"):
        baseline.commitments = [c for c in baseline.commitments if c["id"] != commitment_id]
        baseline.edges = [
            e for e in baseline.edges if commitment_id not in (e["from_id"], e["to_id"])
        ]
    return baseline


async def snapshot_subgraph(household, day: date, person_ids: list[str]) -> Subgraph:
    people = await household.read(
        "MATCH (p:Person) RETURN p.id AS id, p.name AS name, p.role AS role, "
        "p.has_agent AS has_agent, p.can_drive AS can_drive, p.is_dependent AS is_dependent"
    )
    commitments = await household.read(
        "MATCH (c:Commitment) RETURN c.id AS id, c.uid AS uid, c.title AS title, "
        "c.start AS start, c.end AS end, c.owner_id AS owner_id, c.kind AS kind, "
        "c.visibility AS visibility, c.source AS source, c.version AS version"
    )
    commitments = [
        {**c, "start": _iso(c["start"]), "end": _iso(c["end"])}
        for c in commitments
        if datetime.fromisoformat(_iso(c["start"])).date() == day
    ]
    locations = await household.read("MATCH (l:Location) RETURN l.id AS id, l.name AS name")
    travel = await household.read(
        "MATCH (a:Location)-[r:TRAVEL]->(b:Location) "
        "RETURN a.id AS from_id, b.id AS to_id, r.minutes AS minutes"
    )
    queries = {
        "ATTENDS": "MATCH (a:Person)-[r:ATTENDS]->(b:Commitment)",
        "FOR": "MATCH (a:Commitment)-[r:FOR]->(b:Person)",
        "REQUIRES": "MATCH (a:Commitment)-[r:REQUIRES]->(b:Person)",
        "DEPENDS_ON": "MATCH (a:Commitment)-[r:DEPENDS_ON]->(b:Commitment)",
        "AT": "MATCH (a:Commitment)-[r:AT]->(b:Location)",
    }
    all_edges = []
    for kind, query in queries.items():
        rows = await household.read(
            query + " RETURN a.id AS from_id, b.id AS to_id, r.capability AS capability"
        )
        all_edges.extend(
            {
                "type": kind,
                "from_id": row["from_id"],
                "to_id": row["to_id"],
                "props": {"capability": row["capability"]} if kind == "REQUIRES" else {},
            }
            for row in rows
        )
    person_set = set(person_ids)
    known_people = {p["id"] for p in people}
    if not person_set <= known_people:
        raise KeyError(next(iter(person_set - known_people)))
    day_ids = {c["id"] for c in commitments}
    selected = set()
    while True:
        before = (len(selected), len(person_set))
        selected.update(c["id"] for c in commitments if c["owner_id"] in person_set)
        person_set.update(c["owner_id"] for c in commitments if c["id"] in selected)
        for edge in all_edges:
            a, b, kind = edge["from_id"], edge["to_id"], edge["type"]
            if kind == "ATTENDS" and a in person_set and b in day_ids:
                selected.add(b)
            elif kind in ("FOR", "REQUIRES"):
                if b in person_set and a in day_ids:
                    selected.add(a)
                if a in selected:
                    person_set.add(b)
            elif kind == "DEPENDS_ON" and a in selected and b in day_ids:
                selected.add(b)
        if before == (len(selected), len(person_set)):
            break
    selected.update(c["id"] for c in commitments if c["owner_id"] in person_set)
    location_ids = {e["to_id"] for e in all_edges if e["type"] == "AT" and e["from_id"] in selected}
    edges = [
        e
        for e in all_edges
        if (
            (e["type"] == "ATTENDS" and e["from_id"] in person_set and e["to_id"] in selected)
            or (
                e["type"] in ("FOR", "REQUIRES")
                and e["from_id"] in selected
                and e["to_id"] in person_set
            )
            or (e["type"] == "DEPENDS_ON" and e["from_id"] in selected and e["to_id"] in selected)
            or (e["type"] == "AT" and e["from_id"] in selected and e["to_id"] in location_ids)
        )
    ]
    return Subgraph(
        day=day,
        people=[p for p in people if p["id"] in person_set],
        commitments=[c for c in commitments if c["id"] in selected],
        locations=[l for l in locations if l["id"] in location_ids],
        travel=[t for t in travel if t["from_id"] in location_ids and t["to_id"] in location_ids],
        edges=edges,
    )


def validate_plan(
    subgraph: Subgraph,
    changes: list[PlanChange],
    flexibility: dict[str, str],
    *,
    rules_dir: Path = RULES,
) -> SandboxResult:
    if not rules_dir.is_dir():
        raise FileNotFoundError(f"rules directory does not exist: {rules_dir}")
    conn = relate.connect(":memory:")
    try:
        for label, rows in (("Person", subgraph.people), ("Location", subgraph.locations)):
            for row in rows:
                conn.execute(f"CREATE (n:{label}) SET n = $row", {"row": row})
        items = {}
        for original in subgraph.commitments:
            row = dict(original)
            row["start"] = _iso(row["start"])
            row["end"] = _iso(row["end"])
            row["orig_start"] = row["start"]
            row["orig_end"] = row["end"]
            row["orig_owner_id"] = row["owner_id"]
            row["flexibility"] = flexibility.get(row["id"], "fixed")
            if row["flexibility"] not in {"fixed", "movable", "droppable"}:
                raise ValueError(f"invalid flexibility for {row['id']}")
            items[row["id"]] = row
            conn.execute(
                "CREATE (n:Commitment) SET n = $row "
                "SET n.start = datetime($start), n.end = datetime($end), "
                "n.orig_start = datetime($start), n.orig_end = datetime($end)",
                {"row": row, "start": row["start"], "end": row["end"]},
            )
        for edge in subgraph.travel:
            conn.execute(
                "MATCH (a:Location {id: $a}), (b:Location {id: $b}) "
                "CREATE (a)-[:TRAVEL {minutes: $minutes}]->(b)",
                {"a": edge["from_id"], "b": edge["to_id"], "minutes": edge["minutes"]},
            )
        edge_shapes = {
            "ATTENDS": ("Person", "Commitment"),
            "FOR": ("Commitment", "Person"),
            "REQUIRES": ("Commitment", "Person"),
            "DEPENDS_ON": ("Commitment", "Commitment"),
            "AT": ("Commitment", "Location"),
        }
        for edge in subgraph.edges:
            kind = edge["type"]
            if kind not in edge_shapes:
                raise ValueError(f"unknown edge type {kind}")
            source, target = edge_shapes[kind]
            conn.execute(
                f"MATCH (a:{source} {{id: $a}}), (b:{target} {{id: $b}}) "
                f"CREATE (a)-[r:{kind}]->(b) SET r = $props",
                {"a": edge["from_id"], "b": edge["to_id"], "props": edge.get("props", {})},
            )
        known_people = {p["id"] for p in subgraph.people}
        for change in changes:
            if change.commitment_id not in items:
                raise KeyError(change.commitment_id)
            row = items[change.commitment_id]
            if change.kind == "drop":
                conn.execute("CREATE (d:DroppedCommitment) SET d = $row", {"row": row})
                conn.execute(
                    "MATCH (c:Commitment {id: $id})-[:FOR]->(p:Person), "
                    "(d:DroppedCommitment {id: $id}) CREATE (d)-[:FOR]->(p)",
                    {"id": change.commitment_id},
                )
                conn.execute(
                    "MATCH (a:Commitment)-[:DEPENDS_ON]->(c:Commitment {id: $id}), "
                    "(d:DroppedCommitment {id: $id}) CREATE (a)-[:DEPENDS_ON]->(d)",
                    {"id": change.commitment_id},
                )
                conn.execute(
                    "MATCH (c:Commitment {id: $id}) DETACH DELETE c", {"id": change.commitment_id}
                )
                del items[change.commitment_id]
            elif change.kind == "reassign":
                if change.to_person_id not in known_people:
                    raise KeyError(change.to_person_id)
                conn.execute(
                    "MATCH (x:Commitment)-[:DEPENDS_ON]->(c:Commitment {id: $id}) "
                    "MATCH (x)-[r:REQUIRES]->(:Person {id: $old}) "
                    "MATCH (p:Person {id: $person}) "
                    "CREATE (x)-[:REQUIRES {capability: r.capability}]->(p) DELETE r",
                    {
                        "id": change.commitment_id,
                        "old": row["owner_id"],
                        "person": change.to_person_id,
                    },
                )
                conn.execute(
                    "MATCH (p:Person)-[r:ATTENDS]->(c:Commitment {id: $id}) DELETE r",
                    {"id": change.commitment_id},
                )
                conn.execute(
                    "MATCH (c:Commitment {id: $id})-[r:REQUIRES]->(p:Person) DELETE r",
                    {"id": change.commitment_id},
                )
                conn.execute(
                    "MATCH (p:Person {id: $person}), (c:Commitment {id: $id}) "
                    "SET c.owner_id = $person CREATE (p)-[:ATTENDS]->(c)",
                    {"person": change.to_person_id, "id": change.commitment_id},
                )
                for edge in subgraph.edges:
                    if edge["type"] == "REQUIRES" and edge["from_id"] == change.commitment_id:
                        conn.execute(
                            "MATCH (p:Person {id: $person}), (c:Commitment {id: $id}) "
                            "CREATE (c)-[:REQUIRES {capability: $capability}]->(p)",
                            {
                                "person": change.to_person_id,
                                "id": change.commitment_id,
                                "capability": edge["props"]["capability"],
                            },
                        )
            else:
                start = _iso(change.new_start) if change.new_start else row["start"]
                end = _iso(change.new_end) if change.new_end else row["end"]
                if datetime.fromisoformat(start) >= datetime.fromisoformat(end):
                    raise ValueError("effective start must precede end")
                conn.execute(
                    "MATCH (c:Commitment {id: $id}) SET c.start = datetime($start), c.end = datetime($end)",
                    {"id": change.commitment_id, "start": start, "end": end},
                )
                row["start"], row["end"] = start, end
        violations = []
        for path in sorted(rules_dir.glob("*.cypher")):
            for record in conn.execute(
                path.read_text(encoding="utf-8"),
                {"unknown_travel_minutes": UNKNOWN_TRAVEL_MINUTES},
            ).fetchall():
                violations.append(Violation.model_validate(record.data()))
        return SandboxResult(valid=not violations, violations=violations)
    finally:
        conn.close()


async def validate_plan_async(subgraph, changes, flexibility, *, rules_dir: Path = RULES):
    return await asyncio.to_thread(
        validate_plan, subgraph, changes, flexibility, rules_dir=rules_dir
    )
