"""Build the shared graph using household seed data only."""

from dataclasses import asdict
from datetime import timedelta
from pathlib import Path

from ..embed.embedder import Embedder
from ..ingest.ics import expand_calendar
from ..ingest.seed import Seed
from .schema import HOUSEHOLD_CONSTRAINTS, apply_schema
from .visibility import conceal


async def build_household(
    actor, seed: Seed, seed_dir: Path, embedder: Embedder, *, keys
) -> dict[str, int]:
    household = seed.household
    first_day = household.date - timedelta(days=household.date.weekday())
    records = []
    for person in household.people:
        path = seed_dir / f"{person.id}.ics"
        records.extend(expand_calendar(path.read_bytes(), person.id, first_day))
    locations = {loc.name for loc in household.locations}
    for record in records:
        if record.location_name not in locations:
            raise ValueError(f"unknown location {record.location_name!r} in {record.id}")
    today_ids = {r.uid: r.id for r in records if r.start.date() == household.date}
    links = {"FOR": [], "REQUIRES": [], "DEPENDS_ON": []}
    for edge in household.relationships:
        if edge.commitment_uid not in today_ids or (
            edge.depends_on_uid and edge.depends_on_uid not in today_ids
        ):
            raise ValueError(f"relationship UID has no occurrence on {household.date}: {edge}")
        links[edge.type].append(
            {
                "commitment_id": today_ids[edge.commitment_uid],
                "person_id": edge.person_id,
                "capability": edge.capability,
                "depends_on_id": today_ids.get(edge.depends_on_uid),
            }
        )
    # seq keeps the household.yaml order so flat views list people the same way.
    people = [{**p.model_dump(), "seq": i} for i, p in enumerate(household.people)]
    places = [p.model_dump() for p in household.locations]
    travel = []
    for edge in household.travel:
        travel.extend(
            [
                {"from_id": edge.from_id, "to": edge.to, "minutes": edge.minutes},
                {"from_id": edge.to, "to": edge.from_id, "minutes": edge.minutes},
            ]
        )
    commitments = []
    busy_uids = set(household.busy_only)
    vectors = embedder.embed(
        ["Busy" if record.uid in busy_uids else record.title for record in records]
    )
    for record, vector in zip(records, vectors, strict=True):
        row = asdict(record)
        row["start"] = record.start.isoformat()
        row["end"] = record.end.isoformat()
        row["embedding"] = vector
        row["title_sealed"] = None
        if record.uid in busy_uids:
            keys.ensure_key(record.owner_id)
            row["title"], row["title_sealed"] = conceal(keys, record.owner_id, record.title)
            row["visibility"] = "busy_only"
        commitments.append(row)
    cares = [e.model_dump() for e in household.cares_for]
    ledger = [{**e.model_dump(), "date": e.date.isoformat()} for e in household.ledger]
    statements = [
        ("UNWIND $rows AS row CREATE (n:Person) SET n = row", {"rows": people}),
        ("UNWIND $rows AS row CREATE (n:Location) SET n = row", {"rows": places}),
        (
            "UNWIND $rows AS row MATCH (a:Location {id: row.from_id}), (b:Location {id: row.to}) CREATE (a)-[:TRAVEL {minutes: row.minutes}]->(b)",
            {"rows": travel},
        ),
        (
            "UNWIND $rows AS row CREATE (c:Commitment {id: row.id, uid: row.uid, title: row.title, title_sealed: row.title_sealed, start: datetime(row.start), end: datetime(row.end), owner_id: row.owner_id, kind: row.kind, visibility: row.visibility, source: row.source, version: row.version}) SET c.emb = vector(row.embedding, 384, FLOAT32)",
            {"rows": commitments},
        ),
        (
            "UNWIND $rows AS row MATCH (p:Person {id: row.owner_id}), (c:Commitment {id: row.id}) CREATE (p)-[:ATTENDS]->(c)",
            {"rows": commitments},
        ),
        (
            "UNWIND $rows AS row MATCH (c:Commitment {id: row.id}), (l:Location {name: row.location_name}) CREATE (c)-[:AT]->(l)",
            {"rows": commitments},
        ),
        (
            "UNWIND $rows AS row MATCH (a:Person {id: row.from_id}), (b:Person {id: row.to}) CREATE (a)-[:CARES_FOR]->(b)",
            {"rows": cares},
        ),
        (
            "UNWIND $rows AS row MATCH (a:Person {id: row.from_id}), (b:Person {id: row.to}) CREATE (a)-[:COVERED_FOR {date: date(row.date), cost: row.cost, run_id: 'seed'}]->(b)",
            {"rows": ledger},
        ),
        (
            "UNWIND $rows AS row MATCH (c:Commitment {id: row.commitment_id}), (p:Person {id: row.person_id}) CREATE (c)-[:FOR]->(p)",
            {"rows": links["FOR"]},
        ),
        (
            "UNWIND $rows AS row MATCH (c:Commitment {id: row.commitment_id}), (p:Person {id: row.person_id}) CREATE (c)-[:REQUIRES {capability: row.capability}]->(p)",
            {"rows": links["REQUIRES"]},
        ),
        (
            "UNWIND $rows AS row MATCH (c:Commitment {id: row.commitment_id}), (d:Commitment {id: row.depends_on_id}) CREATE (c)-[:DEPENDS_ON]->(d)",
            {"rows": links["DEPENDS_ON"]},
        ),
    ]
    await apply_schema(actor, HOUSEHOLD_CONSTRAINTS)
    await actor.transaction(statements)
    counts = {}
    for label in ("Person", "Location", "Commitment"):
        result = await actor.read(f"MATCH (n:{label}) RETURN count(n) AS n")
        counts[label] = result[0]["n"]
    for kind in (
        "TRAVEL",
        "ATTENDS",
        "AT",
        "CARES_FOR",
        "COVERED_FOR",
        "FOR",
        "REQUIRES",
        "DEPENDS_ON",
    ):
        result = await actor.read(f"MATCH ()-[r:{kind}]->() RETURN count(r) AS n")
        counts[kind] = result[0]["n"]
    return counts
