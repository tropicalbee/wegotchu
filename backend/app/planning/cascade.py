"""Trace hypothetical changes through the household graph without writing it."""

from datetime import date, datetime
from pathlib import Path

from .models import Break, PlanChange

_QUERIES = Path(__file__).resolve().parents[3] / "queries"


def _time(value):
    return value if isinstance(value, datetime) else datetime.fromisoformat(str(value))


async def find_cascade(
    household, changes: list[PlanChange], day: date, max_hops: int = 3
) -> list[Break]:
    if max_hops < 1:
        return []
    rows = await household.read(
        "MATCH (c:Commitment) RETURN c.id AS id, c.owner_id AS owner_id, c.start AS start, c.end AS end"
    )
    effective = {r["id"]: {**r, "start": _time(r["start"]), "end": _time(r["end"])} for r in rows}
    people = await household.read("MATCH (p:Person) RETURN p.id AS id")
    person_ids = {row["id"] for row in people}
    changed_ids = set()
    dropped = []
    for change in changes:
        if change.commitment_id not in effective:
            raise KeyError(change.commitment_id)
        if change.kind == "reassign" and change.to_person_id not in person_ids:
            raise KeyError(change.to_person_id)
        row = effective[change.commitment_id]
        changed_ids.add(change.commitment_id)
        if change.kind == "drop":
            dropped.append(row.copy())
            continue
        if change.new_start is not None:
            row["start"] = change.new_start
        if change.new_end is not None:
            row["end"] = change.new_end
        if row["start"] >= row["end"]:
            raise ValueError("effective start must precede end")
        if change.kind == "reassign":
            row["owner_id"] = change.to_person_id
    for row in dropped:
        effective.pop(row["id"], None)
    effective = {k: v for k, v in effective.items() if v["start"].date() == day}

    def serial(row):
        return {**row, "start": row["start"].isoformat(), "end": row["end"].isoformat()}

    all_rows = [serial(r) for r in effective.values()]
    changed = [serial(r) for k, r in effective.items() if k in changed_ids]
    params = {"changed": changed, "effective": all_rows}
    initial = await household.read((_QUERIES / "cascade.cypher").read_text(), params)
    found = {}
    for r in initial:
        key = (r["commitment_id"], "time_conflict")
        found[key] = Break(**r, hop=1, reason="time_conflict")
    broken = [
        {
            **serial(effective[b.commitment_id]),
            "commitment_id": b.commitment_id,
            "person_id": b.person_id,
        }
        for b in found.values()
    ]
    broken.extend(
        {**serial(r), "commitment_id": r["id"], "person_id": r["owner_id"]}
        for r in dropped
        if r["start"].date() == day
    )
    dependents = await household.read(
        (_QUERIES / "cascade_dependents.cypher").read_text(),
        {"broken": broken, "effective": all_rows},
    )
    for row in dependents:
        key = (row["commitment_id"], "unattended_dependent")
        found[key] = Break(**row, hop=1, reason="unattended_dependent")
    frontier = broken
    for hop in range(2, max_hops + 1):
        next_rows = await household.read(
            (_QUERIES / "cascade_next.cypher").read_text(),
            {"broken": frontier, "effective": all_rows},
        )
        frontier = []
        for row in next_rows:
            key = (row["commitment_id"], row["reason"])
            if key not in found:
                found[key] = Break(**row, hop=hop)
                frontier.append({**serial(effective[row["commitment_id"]]), **row})
        if not frontier:
            break
    return sorted(found.values(), key=lambda b: (b.hop, b.commitment_id, b.reason))
