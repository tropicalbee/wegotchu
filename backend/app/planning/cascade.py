"""Trace hypothetical changes through the household graph without writing it."""

from datetime import date, datetime
from pathlib import Path

from .models import Break, PlanChange, Violation
from .sandbox import apply_trigger, snapshot_subgraph, validate_plan_async

_QUERIES = Path(__file__).resolve().parents[3] / "queries"


def _time(value):
    return value if isinstance(value, datetime) else datetime.fromisoformat(str(value))


def followed_flexibility(
    flexibility: dict[str, str], changes: list[PlanChange], supports: set[str]
) -> dict[str, str]:
    """What goes with a changed event may move or drop with it, unless its owner holds it fixed."""
    result = dict(flexibility)
    for change in changes:
        cid = change.commitment_id
        if cid in supports and change.kind in ("move", "drop") and result.get(cid) != "fixed":
            result[cid] = "movable" if change.kind == "move" else "droppable"
    return result


async def new_violations(
    household,
    day: date,
    trigger: PlanChange,
    changes: list[PlanChange] = (),
    flexibility: dict[str, str] | None = None,
) -> list[Violation]:
    """Rules broken with the trigger and ``changes`` applied that the day did not already break."""
    people = await household.read("MATCH (p:Person) RETURN p.id AS id")
    graph = await snapshot_subgraph(household, day, [p["id"] for p in people])
    before = (await validate_plan_async(graph, [], {})).violations
    changed = apply_trigger(
        graph,
        trigger.commitment_id,
        kind=trigger.kind,
        new_start=trigger.new_start,
        new_end=trigger.new_end,
    )
    after = await validate_plan_async(changed, list(changes), flexibility or {})
    found = [v for v in after.violations if v not in before]
    handed = any(c.kind == "reassign" and c.commitment_id == trigger.commitment_id for c in changes)
    if trigger.kind == "cover" and not handed:
        found.append(Violation(rule="needs_cover", message="Someone still has to take it"))
    return found


async def _cannot_keep(household, trigger: PlanChange, rows: list[dict]) -> str | None:
    """Who holds a moved or longer event that somebody else needs and now has a clash with it."""
    edges = await household.read(
        "MATCH (c:Commitment {id: $id}) "
        "OPTIONAL MATCH (c)-[:FOR]->(f:Person) "
        "OPTIONAL MATCH (c)-[:REQUIRES]->(r:Person) "
        "OPTIONAL MATCH (d:Commitment)-[:DEPENDS_ON]->(c) "
        "OPTIONAL MATCH (c)-[:DEPENDS_ON]->(s:Commitment) "
        "RETURN f.id AS for_id, r.id AS required, d.id AS dependent, s.id AS support",
        {"id": trigger.commitment_id},
    )
    target = next((r for r in rows if r["id"] == trigger.commitment_id), None)
    for_ids = {e["for_id"] for e in edges} - {None}
    if target is None or not (for_ids or any(e["required"] or e["dependent"] for e in edges)):
        return None
    # What goes with the event, or hangs on it, is not a clash with it.
    linked = {e[key] for e in edges for key in ("dependent", "support")}
    others = [r for r in rows if r["id"] not in linked]
    holders = {target["owner_id"], *(e["required"] for e in edges)} - {None} - for_ids
    for holder in sorted(holders):
        clashes = await household.read(
            (_QUERIES / "cascade.cypher").read_text(),
            {"changed": [{**target, "owner_id": holder}], "effective": others},
        )
        if clashes:
            return holder
    return None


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
    # The first change is the trigger; only it takes what it depends on out of step.
    first = changes[0] if changes else None
    before = effective.get(first.commitment_id, {}) if first else {}
    was, ended = before.get("start"), before.get("end")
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
    handed = first is not None and any(
        c.kind == "reassign" and c.commitment_id == first.commitment_id for c in changes
    )
    # An event nobody has taken over yet clashes with nothing new.
    still = first.commitment_id if first and first.kind == "cover" and not handed else None
    changed = [serial(r) for k, r in effective.items() if k in changed_ids and k != still]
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
    if first and (first.kind == "drop" or first.new_start not in (None, was)):
        supports = await household.read(
            (_QUERIES / "cascade_support.cypher").read_text(),
            {
                "trigger": first.commitment_id,
                "effective": [r for r in all_rows if r["id"] not in changed_ids],
            },
        )
        for row in supports:
            found[(row["commitment_id"], "support")] = Break(**row, hop=1, reason="support")
    if first and not handed and first.commitment_id in effective:
        row = effective[first.commitment_id]
        holder = None
        if first.kind == "cover":
            holder = row["owner_id"]
        elif first.kind in ("move", "extend") and (row["start"] != was or row["end"] > ended):
            holder = await _cannot_keep(household, first, all_rows)
        if holder is not None:
            found[(first.commitment_id, "needs_cover")] = Break(
                commitment_id=first.commitment_id, person_id=holder, hop=1, reason="needs_cover"
            )
    return sorted(found.values(), key=lambda b: (b.hop, b.commitment_id, b.reason))
