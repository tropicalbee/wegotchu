"""Approvals and the single-transaction apply of a chosen plan."""

import json
import logging
from collections.abc import Mapping
from datetime import UTC, date, datetime
from typing import Literal
from uuid import uuid4

from pydantic import BaseModel

from ..config import COST_REASSIGN
from ..graph.actor import GuardFailed
from ..graph.tombstone import tombstone_statements
from .models import PlanChange
from .sandbox import apply_trigger, snapshot_subgraph, validate_plan_async

log = logging.getLogger(__name__)

HOUSEHOLD_CHANGED = "household changed, re-run"

VERSION_GUARD = (
    "UNWIND $expected AS e MATCH (c:Commitment {id: e.id, version: e.version}) RETURN c.id"
)
# Marks the plan applied inside the apply transaction; no row means someone applied it first.
APPLIED_GUARD = (
    "MATCH (p:Plan {id: $id}) WHERE coalesce(p.applied, false) = false "
    "SET p.applied = true, p.applied_at = datetime($now) RETURN p.id"
)
COVERED_FOR_CYPHER = (
    "MATCH (a:Person {id: $absorber}), (b:Person {id: $original}) "
    "CREATE (a)-[:COVERED_FOR {date: date($day), cost: $cost, run_id: $run_id}]->(b)"
)


class HouseholdChanged(RuntimeError):
    """A commitment changed after the plan was built."""


class NotApproved(RuntimeError):
    """Not every affected person has approved the plan."""


class AlreadyApplied(RuntimeError):
    """The plan was applied before."""


class PlanExpired(RuntimeError):
    """The plan's day is already past."""


class PlanCancelled(RuntimeError):
    """A household member cancelled the plan."""


class PlanNotApplicable(RuntimeError):
    """The plan is invalid, rejected, or empty; ``args[0]`` holds the reason."""


class PlanNotFound(KeyError):
    """No plan with that id."""


class _Plan(BaseModel):
    plan_id: str
    run_id: str
    applied: bool
    cancelled: bool
    valid: bool
    rejected_for: str | None
    changes: list[dict]
    disruption: dict | None


async def _load_plan(household, plan_id: str) -> _Plan:
    plans = await household.read(
        "MATCH (r:Run)-[:PROPOSED]->(p:Plan {id: $id}) RETURN r.id AS run_id, p.applied AS applied, "
        "p.cancelled_at IS NOT NULL AS cancelled, p.valid AS valid, p.rejected_for AS rejected_for",
        {"id": plan_id},
    )
    if not plans:
        raise PlanNotFound(plan_id)
    rejections = await household.read(
        "MATCH (:Plan {id: $id})-[rf:REJECTED_FOR]->(:Person) RETURN rf.reason AS reason ORDER BY rf.reason",
        {"id": plan_id},
    )
    rejected_for = plans[0]["rejected_for"] or (rejections[0]["reason"] if rejections else None)
    rows = await household.read(
        "MATCH (:Plan {id: $id})-[:HAS_CHANGE]->(c:Change) "
        "RETURN c.commitment_id AS commitment_id, c.from_value AS from_value, "
        "c.to_value AS to_value, c.version AS version ORDER BY c.id",
        {"id": plan_id},
    )
    changes = [
        {
            "commitment_id": row["commitment_id"],
            "version": row["version"],
            "original": json.loads(row["from_value"] or "{}"),
            "change": json.loads(row["to_value"]),
        }
        for row in rows
    ]
    disruption = await household.read(
        "MATCH (:Run {id: $run})-[:TRIGGERED_BY]->(:Disruption)-[a:AFFECTS]->(c) "
        "WHERE c:Commitment OR c:RemovedCommitment "
        "RETURN c.id AS commitment_id, a.kind AS kind, a.new_start AS new_start, "
        "a.new_end AS new_end, a.version AS version",
        {"run": plans[0]["run_id"]},
    )
    return _Plan(
        plan_id=plan_id,
        run_id=plans[0]["run_id"],
        applied=bool(plans[0]["applied"]),
        cancelled=bool(plans[0]["cancelled"]),
        valid=plans[0]["valid"] is not False,
        rejected_for=rejected_for,
        changes=changes,
        disruption=disruption[0] if disruption else None,
    )


def _ensure_applicable(plan: _Plan) -> None:
    """Refuse empty, invalid and rejected plans."""
    if not plan.changes:
        raise PlanNotApplicable("empty")
    if not plan.valid:
        raise PlanNotApplicable("invalid")
    if plan.rejected_for:
        raise PlanNotApplicable(f"rejected: {plan.rejected_for}")


def original_day(originals) -> date | None:
    """The day of the first recorded original start, in that start's own offset."""
    return next(
        (
            datetime.fromisoformat(str(original["start"])).date()
            for original in originals
            if original.get("start")
        ),
        None,
    )


async def _day_of(household, plan: _Plan) -> date | None:
    """The day a plan is about: its first recorded original start, else the trigger's date."""
    day = original_day(item["original"] for item in plan.changes)
    if day is None and plan.disruption is not None:
        rows = await household.read(
            "MATCH (c:Commitment {id: $id}) RETURN c.start AS start",
            {"id": plan.disruption["commitment_id"]},
        )
        if rows:
            day = datetime.fromisoformat(str(rows[0]["start"])).date()
    return day


async def plan_day(household, plan_id: str) -> date | None:
    """The day a plan is about, or None when it records no change and no trigger date."""
    return await _day_of(household, await _load_plan(household, plan_id))


async def _ensure_open(household, plan: _Plan, today: date | None) -> None:
    """Refuse a cancelled plan, and a plan whose day is before ``today`` when it is given."""
    if plan.cancelled:
        raise PlanCancelled("plan cancelled")
    if today is not None:
        day = await _day_of(household, plan)
        if day is not None and day < today:
            raise PlanExpired("plan expired; ask again")


async def cancel_plan(household, plan_id: str, person_id: str) -> tuple[str, bool]:
    """Mark an unapplied plan cancelled; return its run id and whether this call cancelled it."""
    plan = await _load_plan(household, plan_id)
    if plan.applied:
        raise AlreadyApplied(plan_id)
    if plan.cancelled:
        return plan.run_id, False
    await household.write(
        "MATCH (p:Plan {id: $id}) WHERE p.cancelled_at IS NULL "
        "SET p.cancelled_at = datetime($now), p.cancelled_by = $person",
        {"id": plan_id, "now": datetime.now(UTC).isoformat(), "person": person_id},
    )
    return plan.run_id, True


async def record_approval(
    household,
    plan_id: str,
    person_id: str,
    decision: Literal["approve", "decline"],
    *,
    today: date | None = None,
) -> None:
    if decision not in ("approve", "decline"):
        raise ValueError("decision must be 'approve' or 'decline'")
    plan = await _load_plan(household, plan_id)
    if plan.applied:
        raise AlreadyApplied(plan_id)
    await _ensure_open(household, plan, today)
    if decision == "approve":
        _ensure_applicable(plan)
    await household.transaction(
        [
            (
                (
                    "MATCH (:Plan {id: $plan})-[:APPROVED_BY]->(a:Approval {person_id: $person}) "
                    "DETACH DELETE a"
                ),
                {"plan": plan_id, "person": person_id},
            ),
            (
                (
                    "MATCH (p:Plan {id: $plan}) "
                    "CREATE (p)-[:APPROVED_BY]->(:Approval {person_id: $person, "
                    "decision: $decision, ts: datetime($ts)})"
                ),
                {
                    "plan": plan_id,
                    "person": person_id,
                    "decision": decision,
                    "ts": datetime.now(UTC).isoformat(),
                },
            ),
        ]
    )


async def affected_people(household, plan_id: str) -> list[str]:
    """Everyone the plan touches, minus dependents.

    That is the owners, new owners and required people of the changed commitments, the
    non-dependent people they are FOR, and the owners and required people of commitments
    that DEPEND_ON a changed one (one hop).
    """
    plan = await _load_plan(household, plan_id)
    ids = {c["commitment_id"] for c in plan.changes}
    candidates = set()
    for item in plan.changes:
        if item["original"].get("owner_id"):
            candidates.add(item["original"]["owner_id"])
        if item["change"].get("to_person_id"):
            candidates.add(item["change"]["to_person_id"])
    rows = await household.read(
        "UNWIND $ids AS id MATCH (c:Commitment {id: id}) "
        "OPTIONAL MATCH (c)-[:REQUIRES]->(r:Person) "
        "OPTIONAL MATCH (c)-[:FOR]->(f:Person) "
        "RETURN c.owner_id AS owner, r.id AS required, f.id AS for_person",
        {"ids": sorted(ids)},
    )
    for row in rows:
        candidates.update(v for v in (row["owner"], row["required"], row["for_person"]) if v)
    reliant = await household.read(
        "UNWIND $ids AS id MATCH (d:Commitment)-[:DEPENDS_ON]->(:Commitment {id: id}) "
        "OPTIONAL MATCH (d)-[:REQUIRES]->(r:Person) "
        "RETURN d.owner_id AS owner, r.id AS required",
        {"ids": sorted(ids)},
    )
    for row in reliant:
        candidates.update(v for v in (row["owner"], row["required"]) if v)
    people = await household.read(
        "UNWIND $ids AS id MATCH (p:Person {id: id}) WHERE p.is_dependent = false RETURN p.id AS id",
        {"ids": sorted(candidates)},
    )
    return sorted(row["id"] for row in people)


async def _check_approvals(household, plan_id: str) -> None:
    approvals = await household.read(
        "MATCH (:Plan {id: $id})-[:APPROVED_BY]->(a:Approval) "
        "RETURN a.person_id AS person, a.decision AS decision",
        {"id": plan_id},
    )
    decisions = {row["person"]: row["decision"] for row in approvals}
    declined = sorted(p for p, d in decisions.items() if d == "decline")
    missing = sorted(p for p in await affected_people(household, plan_id) if p not in decisions)
    if declined or missing:
        parts = []
        if missing:
            parts.append(f"missing approval from {', '.join(missing)}")
        if declined:
            parts.append(f"declined by {', '.join(declined)}")
        raise NotApproved("; ".join(parts))


def _change_statements(
    item: dict, capabilities: dict[str, list[str]], *, plan_id: str, now: datetime
) -> list[tuple[str, dict]]:
    """Cypher for one change; same semantics as the sandbox."""
    kind, cid = item["kind"], item["commitment_id"]
    if kind == "drop":
        return tombstone_statements([cid], now, plan_id)
    if kind == "reassign":
        target = item["to_person_id"]
        statements = [
            ("MATCH (:Person)-[r:ATTENDS]->(c:Commitment {id: $id}) DELETE r", {"id": cid}),
            ("MATCH (c:Commitment {id: $id})-[r:REQUIRES]->(:Person) DELETE r", {"id": cid}),
            (
                (
                    "MATCH (p:Person {id: $person}), (c:Commitment {id: $id}) "
                    "SET c.owner_id = $person CREATE (p)-[:ATTENDS]->(c)"
                ),
                {"id": cid, "person": target},
            ),
        ]
        for capability in capabilities.get(cid, []):
            statements.append(
                (
                    (
                        "MATCH (p:Person {id: $person}), (c:Commitment {id: $id}) "
                        "CREATE (c)-[:REQUIRES {capability: $capability}]->(p)"
                    ),
                    {"id": cid, "person": target, "capability": capability},
                )
            )
        return statements
    sets, params = [], {"id": cid}
    if item.get("new_start"):
        sets.append("c.start = datetime($new_start)")
        params["new_start"] = str(item["new_start"])
    if item.get("new_end"):
        sets.append("c.end = datetime($new_end)")
        params["new_end"] = str(item["new_end"])
    if not sets:
        return []
    return [(f"MATCH (c:Commitment {{id: $id}}) SET {', '.join(sets)}", params)]


def _describe(item: dict, titles: dict[str, str], names: dict[str, str]) -> dict[str, str]:
    """Plain-language memory lines per person for one change."""
    title = titles.get(item["commitment_id"], item["commitment_id"])
    original = item["original"].get("owner_id")
    when = ""
    if item["kind"] in ("move", "extend") and item.get("new_end"):
        end = datetime.fromisoformat(str(item["new_end"]))
        start = datetime.fromisoformat(str(item["new_start"])) if item.get("new_start") else None
        span = f"{start:%H:%M}-{end:%H:%M}" if start else f"until {end:%H:%M}"
        when = f" to {span} on {end.date().isoformat()}"
    lines = {}
    if item["kind"] == "reassign":
        target = item["to_person_id"]
        if original:
            lines[original] = f"Handed over {title} to {names.get(target, target)}"
        lines[target] = f"Took over {title} from {names.get(original, original)}"
    elif item["kind"] == "drop":
        if original:
            lines[original] = f"Dropped {title}"
    elif original:
        lines[original] = f"Moved {title}{when}"
    return lines


async def _revalidate(household, plan: _Plan) -> None:
    """Check the approved changes against current shared commitments and travel."""
    try:
        changes = [PlanChange.model_validate(item["change"]) for item in plan.changes]
        flexibility = {
            change.commitment_id: "movable" if change.kind == "move" else "droppable"
            for change in changes
            if change.kind in ("move", "drop")
        }
        people = set(await affected_people(household, plan.plan_id))
        for item in plan.changes:
            people.update(
                value
                for value in (item["original"].get("owner_id"), item["change"].get("to_person_id"))
                if value
            )
        if plan.disruption is not None:
            rows = await household.read(
                "MATCH (c:Commitment {id: $id}) RETURN c.owner_id AS owner",
                {"id": plan.disruption["commitment_id"]},
            )
            if not rows:
                raise KeyError(plan.disruption["commitment_id"])
            people.add(rows[0]["owner"])
        day = await _day_of(household, plan)
        if day is None:
            raise ValueError("plan has no household day")
        subgraph = await snapshot_subgraph(household, day, sorted(people))
        if plan.disruption is not None:
            disruption = plan.disruption
            subgraph = apply_trigger(
                subgraph,
                disruption["commitment_id"],
                kind="drop" if disruption["kind"] == "cancel" else disruption["kind"],
                new_start=datetime.fromisoformat(str(disruption["new_start"]))
                if disruption["new_start"]
                else None,
                new_end=datetime.fromisoformat(str(disruption["new_end"]))
                if disruption["new_end"]
                else None,
            )
        result = await validate_plan_async(subgraph, changes, flexibility)
    except (KeyError, ValueError):
        raise HouseholdChanged(HOUSEHOLD_CHANGED) from None
    if not result.valid:
        raise HouseholdChanged(HOUSEHOLD_CHANGED)


async def apply_plan(
    household,
    plan_id: str,
    *,
    private: Mapping[str, object] | None = None,
    today: date | None = None,
) -> str:
    """Apply the run's disruption and the plan in one transaction; return the bookmark."""
    plan = await _load_plan(household, plan_id)
    if plan.applied:
        raise AlreadyApplied(plan_id)
    await _ensure_open(household, plan, today)
    _ensure_applicable(plan)
    await _check_approvals(household, plan_id)
    await _revalidate(household, plan)

    items = []
    if plan.disruption is not None:
        d = plan.disruption
        kind = "drop" if d["kind"] == "cancel" else d["kind"]
        items.append(
            {
                "kind": kind,
                "commitment_id": d["commitment_id"],
                "new_start": d["new_start"],
                "new_end": d["new_end"],
                "original": {},
            }
        )
    for change in plan.changes:
        items.append({**change["change"], "original": change["original"]})

    expected: dict[str, int | None] = {}
    if plan.disruption is not None:
        expected[plan.disruption["commitment_id"]] = plan.disruption["version"]
    for change in plan.changes:
        expected[change["commitment_id"]] = change["version"]
    touched = sorted(expected)

    rows = await household.read(
        "UNWIND $ids AS id MATCH (c:Commitment {id: id}) "
        "OPTIONAL MATCH (c)-[r:REQUIRES]->(:Person) "
        "RETURN c.id AS id, c.title AS title, r.capability AS capability",
        {"ids": touched},
    )
    capabilities: dict[str, list[str]] = {}
    titles = {}
    for row in rows:
        titles[row["id"]] = row["title"]
        if row["capability"]:
            capabilities.setdefault(row["id"], []).append(row["capability"])
    people = await household.read("MATCH (p:Person) RETURN p.id AS id, p.name AS name")
    names = {p["id"]: p["name"] for p in people}

    now = datetime.now(UTC)
    statements: list[tuple[str, dict]] = [
        (VERSION_GUARD, {"expected": [{"id": k, "version": v} for k, v in expected.items()]}),
        (APPLIED_GUARD, {"id": plan_id, "now": now.isoformat()}),
    ]
    for item in items:
        statements.extend(_change_statements(item, capabilities, plan_id=plan_id, now=now))
    statements.append(
        (
            "UNWIND $ids AS id MATCH (c:Commitment {id: id}) SET c.version = c.version + 1",
            {"ids": touched},
        )
    )
    for change in plan.changes:
        item = change["change"]
        original = change["original"].get("owner_id")
        if item["kind"] != "reassign" or not original or original == item["to_person_id"]:
            continue
        day = datetime.fromisoformat(str(change["original"]["start"])).date()
        statements.append(
            (
                COVERED_FOR_CYPHER,
                {
                    "absorber": item["to_person_id"],
                    "original": original,
                    "day": day.isoformat(),
                    "cost": COST_REASSIGN,
                    "run_id": plan.run_id,
                },
            )
        )

    try:
        bookmark = await household.transaction(statements, guards={0: len(expected), 1: 1})
    except GuardFailed:
        if (await _load_plan(household, plan_id)).applied:
            raise AlreadyApplied(plan_id) from None
        raise HouseholdChanged(HOUSEHOLD_CHANGED) from None
    await household.flush()

    if private:
        lines: dict[str, list[str]] = {}
        for change in plan.changes:
            item = {**change["change"], "original": change["original"]}
            for person, line in _describe(item, titles, names).items():
                lines.setdefault(person, []).append(line)
        await _remember(private, lines, plan.run_id)
    return bookmark


async def _remember(private, lines: dict[str, list[str]], run_id: str) -> None:
    """Record what each person agreed to in their own private store.

    The household is already committed, so a failed memory write is logged, not raised.
    """
    for person, parts in lines.items():
        store = private.get(person)
        if store is None:
            continue
        text = "; ".join(parts)
        try:
            await store.write(
                "CREATE (:Memory {id: $id, ts: datetime($ts), run_id: $run_id, text: $text})",
                {
                    "id": uuid4().hex,
                    "ts": datetime.now(UTC).isoformat(),
                    "run_id": run_id,
                    "text": store.seal(text),
                },
            )
            await store.flush()
        except Exception:
            log.exception("could not record memory for %s", person)


__all__ = [
    "AlreadyApplied",
    "HouseholdChanged",
    "NotApproved",
    "PlanCancelled",
    "PlanExpired",
    "PlanNotApplicable",
    "PlanNotFound",
    "affected_people",
    "apply_plan",
    "cancel_plan",
    "original_day",
    "plan_day",
    "record_approval",
]
