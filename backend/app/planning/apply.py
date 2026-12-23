"""Approvals and the single-transaction apply of a chosen plan."""

import json
import logging
from collections.abc import Mapping
from datetime import UTC, date, datetime, time, timedelta
from typing import Literal
from uuid import uuid4
from zoneinfo import ZoneInfo

from pydantic import BaseModel

from ..config import COST_REASSIGN, PLAN_FALLBACK_OPEN_HOURS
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
    "CREATE (a)-[:COVERED_FOR {date: date($day), cost: $cost, run_id: $run_id, "
    "at: datetime($at), last_resort: $last_resort}]->(b)"
)


class HouseholdChanged(RuntimeError):
    """A commitment changed after the plan was built."""


class NotApproved(RuntimeError):
    """Not every affected person has approved the plan."""


class AlreadyApplied(RuntimeError):
    """The plan was applied before."""


class PlanClosed(RuntimeError):
    """The plan's close time has passed."""


PlanExpired = PlanClosed


class PlanSuperseded(RuntimeError):
    """Another plan of the same run was applied."""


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
    superseded_by: str | None
    started_at: datetime
    valid: bool
    rejected_for: str | None
    last_resort: bool
    declined: bool
    changes: list[dict]
    disruption: dict | None


def _aware(value, zone: ZoneInfo | None = None) -> datetime:
    """A datetime from the graph or an ISO string, assumed to be in ``zone`` (UTC) when naive."""
    moment = value if isinstance(value, datetime) else datetime.fromisoformat(str(value))
    return moment if moment.tzinfo else moment.replace(tzinfo=zone or UTC)


async def _load_plan(household, plan_id: str) -> _Plan:
    plans = await household.read(
        "MATCH (r:Run)-[:PROPOSED]->(p:Plan {id: $id}) RETURN r.id AS run_id, p.applied AS applied, "
        "p.cancelled_at IS NOT NULL AS cancelled, p.valid AS valid, p.rejected_for AS rejected_for, "
        "coalesce(p.last_resort, false) AS last_resort, "
        "p.superseded_by AS superseded_by, r.started_at AS started_at",
        {"id": plan_id},
    )
    if not plans:
        raise PlanNotFound(plan_id)
    declines = await household.read(
        "MATCH (:Plan {id: $id})-[:APPROVED_BY]->(a:Approval {decision: 'decline'}) "
        "RETURN count(a) AS n",
        {"id": plan_id},
    )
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
        superseded_by=plans[0]["superseded_by"],
        started_at=_aware(plans[0]["started_at"]),
        valid=plans[0]["valid"] is not False,
        rejected_for=rejected_for,
        last_resort=bool(plans[0]["last_resort"]),
        declined=declines[0]["n"] > 0,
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


ENDED_STATES = ("applied", "superseded", "cancelled", "closed")


def is_outdated(versions) -> bool:
    """Whether a plan no longer fits, from (recorded, live) commitment version pairs.

    A missing live commitment has live ``None``. The one rule for the card, inbox and guards.
    """
    return any(
        live is None or (recorded is not None and live != recorded) for recorded, live in versions
    )


async def _versions_changed(household, plan: _Plan) -> bool:
    recorded = [(item["commitment_id"], item["version"]) for item in plan.changes]
    if plan.disruption is not None:
        recorded.append((plan.disruption["commitment_id"], plan.disruption["version"]))
    rows = await household.read(
        "UNWIND $ids AS id MATCH (c:Commitment {id: id}) RETURN c.id AS id, c.version AS version",
        {"ids": sorted({cid for cid, _ in recorded})},
    )
    live = {row["id"]: row["version"] for row in rows}
    return is_outdated([(version, live.get(cid)) for cid, version in recorded])


async def plan_outdated(household, plan_id: str, state: str) -> bool:
    """``is_outdated`` for a plan in ``state``; an ended plan is never outdated."""
    if state in ENDED_STATES:
        return False
    return await _versions_changed(household, await _load_plan(household, plan_id))


async def plan_standing(household, plan_id: str, now) -> tuple[str, bool] | None:
    """(state, outdated) for a plan listed beside others; None when its stored change is
    unreadable, so that plan is left out and the rest still work."""
    try:
        state, _close = await plan_status(household, plan_id, now)
        return state, await plan_outdated(household, plan_id, state)
    except (ValueError, TypeError, AttributeError) as err:
        log.error("plan %s has an unreadable stored change (%s)", plan_id, type(err).__name__)
        return None


async def supersede_earlier(household, run_id: str, now: datetime) -> None:
    """Close open plans of earlier runs about the same commitment as this run's best plan.

    Runs in this run's own retry chain are left alone.
    """
    best = await household.read(
        "MATCH (:Run {id: $run})-[:PROPOSED]->(p:Plan) "
        "WHERE p.valid = true AND p.rejected_for IS NULL "
        "RETURN p.id AS id ORDER BY p.score, p.id LIMIT 1",
        {"run": run_id},
    )
    if not best:
        return
    chain = await household.read(
        "MATCH (:Run {id: $run})-[:RETRY_OF*1..8]->(a:Run) RETURN DISTINCT a.id AS id",
        {"run": run_id},
    )
    rows = await household.read(
        "MATCH (:Run {id: $run})-[:TRIGGERED_BY]->(:Disruption)-[:AFFECTS]->(c) "
        "WITH c.id AS trigger "
        "MATCH (o:Run {mode: 'graph'})-[:TRIGGERED_BY]->(:Disruption)-[:AFFECTS]->(t) "
        "WHERE t.id = trigger AND o.id <> $run AND NOT o.id IN $chain "
        "MATCH (o)-[:PROPOSED]->(p:Plan) "
        "WHERE coalesce(p.applied, false) = false AND p.cancelled_at IS NULL "
        "AND p.superseded_by IS NULL RETURN DISTINCT p.id AS id",
        {"run": run_id, "chain": [row["id"] for row in chain]},
    )
    for row in rows:
        standing = await plan_standing(household, row["id"], now)
        if standing and standing[0] == "open":
            await household.write(
                "MATCH (p:Plan {id: $id}) SET p.superseded_by = $by, p.superseded_at = datetime($now)",
                {"id": row["id"], "by": best[0]["id"], "now": now.isoformat()},
            )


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


async def _trigger_day(household, plan: _Plan) -> date | None:
    """The date of the commitment the disruption hit, in that commitment's own offset."""
    if plan.disruption is None:
        return None
    rows = await household.read(
        "MATCH (c:Commitment {id: $id}) RETURN c.start AS start",
        {"id": plan.disruption["commitment_id"]},
    )
    return datetime.fromisoformat(str(rows[0]["start"])).date() if rows else None


async def _day_of(household, plan: _Plan) -> date | None:
    """The day a plan is about: its first recorded original start, else the trigger's date."""
    day = original_day(item["original"] for item in plan.changes)
    return day if day is not None else await _trigger_day(household, plan)


async def plan_day(household, plan_id: str) -> date | None:
    """The day a plan is about, or None when it records no change and no trigger date."""
    return await _day_of(household, await _load_plan(household, plan_id))


def close_at_from_rows(
    originals, started_at: datetime, zone: ZoneInfo, trigger_day: date | None = None
) -> datetime:
    """When a plan closes: the earliest recorded original start.

    With no recorded start, the start of the day after the trigger's day in ``zone``; with
    neither, ``PLAN_FALLBACK_OPEN_HOURS`` after the run started. The inbox and the guards both
    use this one rule.
    """
    starts = [_aware(original["start"], zone) for original in originals if original.get("start")]
    if starts:
        return min(starts)
    if trigger_day is not None:
        return datetime.combine(trigger_day + timedelta(days=1), time.min, tzinfo=zone)
    return _aware(started_at) + timedelta(hours=PLAN_FALLBACK_OPEN_HOURS)


async def household_zone(household) -> ZoneInfo:
    rows = await household.read("MATCH (h:Household {id: 'household'}) RETURN h.timezone AS zone")
    return ZoneInfo(rows[0]["zone"] if rows and rows[0]["zone"] else "America/Los_Angeles")


async def _close_at(household, plan: _Plan) -> datetime:
    originals = [item["original"] for item in plan.changes]
    recorded = any(original.get("start") for original in originals)
    trigger_day = None if recorded else await _trigger_day(household, plan)
    return close_at_from_rows(
        originals, plan.started_at, await household_zone(household), trigger_day
    )


async def plan_close_at(household, plan_id: str) -> datetime:
    """The instant a plan stops taking decisions (aware)."""
    return await _close_at(household, await _load_plan(household, plan_id))


def plan_state(
    *,
    applied: bool,
    superseded: bool,
    cancelled: bool,
    closed: bool,
    rejected: bool,
    declined: bool,
) -> str:
    """The one known state of a plan; the first true flag in this order wins."""
    for name, flag in (
        ("applied", applied),
        ("superseded", superseded),
        ("cancelled", cancelled),
        ("closed", closed),
        ("rejected", rejected),
        ("declined", declined),
    ):
        if flag:
            return name
    return "open"


async def plan_status(household, plan_id: str, now: datetime | None) -> tuple[str, datetime]:
    """The plan's state at ``now`` and its close time."""
    plan = await _load_plan(household, plan_id)
    close_at = await _close_at(household, plan)
    state = plan_state(
        applied=plan.applied,
        superseded=bool(plan.superseded_by),
        cancelled=plan.cancelled,
        closed=now is not None and now >= close_at,
        rejected=not plan.valid or bool(plan.rejected_for),
        declined=plan.declined,
    )
    return state, close_at


async def _ensure_open(household, plan: _Plan, now: datetime | None) -> None:
    """Refuse a superseded, cancelled, closed or outdated plan; ``now=None`` skips the clock check."""
    if plan.superseded_by:
        raise PlanSuperseded("another plan for this run was applied")
    if plan.cancelled:
        raise PlanCancelled("plan cancelled")
    if now is not None and now >= await _close_at(household, plan):
        raise PlanClosed("plan closed: the time has passed")
    if await _versions_changed(household, plan):
        raise HouseholdChanged(HOUSEHOLD_CHANGED)


async def cancel_plan(household, plan_id: str, person_id: str) -> tuple[str, bool]:
    """Mark an unapplied plan cancelled; return its run id and whether this call cancelled it."""
    plan = await _load_plan(household, plan_id)
    if plan.applied:
        raise AlreadyApplied(plan_id)
    if plan.cancelled or plan.superseded_by:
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
    now: datetime | None = None,
    decided_by: str | None = None,
) -> None:
    """Store one person's decision, replacing their earlier one.

    ``decided_by`` is the person who recorded it when that is not ``person_id`` (a proxy,
    carer or admin deciding for someone who has not joined).
    """
    if decision not in ("approve", "decline"):
        raise ValueError("decision must be 'approve' or 'decline'")
    plan = await _load_plan(household, plan_id)
    if plan.applied:
        raise AlreadyApplied(plan_id)
    await _ensure_open(household, plan, now)
    if decision == "approve":
        _ensure_applicable(plan)
    by = decided_by if decided_by and decided_by != person_id else None
    create = (
        "MATCH (p:Plan {id: $plan}) "
        "CREATE (p)-[:APPROVED_BY]->(a:Approval {person_id: $person, "
        "decision: $decision, ts: datetime($ts)})"
    )
    if by:
        create += " SET a.decided_by = $by"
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
                create,
                {
                    "plan": plan_id,
                    "person": person_id,
                    "decision": decision,
                    "ts": datetime.now(UTC).isoformat(),
                    **({"by": by} if by else {}),
                },
            ),
        ]
    )


async def is_joined(household, auth_signed_in: set[str], person_id: str) -> bool:
    """True for a person with a live token and an agent: they decide for themselves only."""
    rows = await household.read(
        "MATCH (p:Person {id: $id}) RETURN p.has_agent AS has_agent", {"id": person_id}
    )
    return bool(rows and rows[0]["has_agent"] and person_id in auth_signed_in)


async def who_may_decide_for(household, auth_signed_in: set[str], person_id: str) -> set[str]:
    """Who may record a decision for an adult who has not joined (ADR-023).

    A joined person (live token and an agent) decides for themselves only. For anyone else the
    first tier with a reachable person decides: the named proxy, then the carers, then the
    admins; an admin may always decide as the last resort. Reachable means a live token, an
    agent, not a guest and not the person themselves. Empty when nobody can be reached.
    """
    rows = await household.read(
        "MATCH (p:Person) RETURN p.id AS id, p.has_agent AS has_agent, "
        "p.is_dependent AS dependent, p.guest AS guest, p.admin AS admin"
    )
    people = {row["id"]: row for row in rows}
    target = people.get(person_id)
    if target is None or target["dependent"]:
        return set()
    if person_id in auth_signed_in and target["has_agent"]:
        return set()

    def reachable(ids) -> set[str]:
        return {
            pid
            for pid in ids
            if pid != person_id
            and pid in auth_signed_in
            and pid in people
            and people[pid]["has_agent"]
            and not people[pid]["guest"]
            and not people[pid]["dependent"]
        }

    proxies = await household.read(
        "MATCH (a:Person)-[:DECIDES_FOR]->(:Person {id: $id}) RETURN a.id AS id", {"id": person_id}
    )
    carers = await household.read(
        "MATCH (a:Person)-[:CARES_FOR]->(:Person {id: $id}) RETURN a.id AS id", {"id": person_id}
    )
    admins = reachable(pid for pid, row in people.items() if row["admin"])
    for tier in (reachable(r["id"] for r in proxies), reachable(r["id"] for r in carers), admins):
        if tier:
            return tier | admins
    return set()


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
    # What the person's own calendar last said, so a later sync does not undo this change.
    remember = (
        (
            "MATCH (c:Commitment {id: $id}) "
            "SET c.calendar_owner = coalesce(c.calendar_owner, c.owner_id), "
            "c.src_start = coalesce(c.src_start, c.start), c.src_end = coalesce(c.src_end, c.end)"
        ),
        {"id": cid},
    )
    if kind == "drop":
        return [remember, *tombstone_statements([cid], now, plan_id)]
    if kind == "reassign":
        target = item["to_person_id"]
        statements = [
            remember,
            (
                # What hangs on a handed-over drive is now the new driver's to fulfil.
                (
                    "MATCH (x:Commitment)-[:DEPENDS_ON]->(:Commitment {id: $id}) "
                    "MATCH (x)-[r:REQUIRES]->(:Person {id: $old}) "
                    "MATCH (p:Person {id: $person}) "
                    "CREATE (x)-[:REQUIRES {capability: r.capability}]->(p) DELETE r"
                ),
                {"id": cid, "old": item.get("original", {}).get("owner_id"), "person": target},
            ),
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
    return [remember, (f"MATCH (c:Commitment {{id: $id}}) SET {', '.join(sets)}", params)]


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
    now: datetime | None = None,
) -> str:
    """Apply the run's disruption and the plan in one transaction; return the bookmark."""
    plan = await _load_plan(household, plan_id)
    if plan.applied:
        raise AlreadyApplied(plan_id)
    await _ensure_open(household, plan, now)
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

    stamp = datetime.now(UTC)
    statements: list[tuple[str, dict]] = [
        (VERSION_GUARD, {"expected": [{"id": k, "version": v} for k, v in expected.items()]}),
        (APPLIED_GUARD, {"id": plan_id, "now": stamp.isoformat()}),
    ]
    for item in items:
        statements.extend(_change_statements(item, capabilities, plan_id=plan_id, now=stamp))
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
                    "at": stamp.isoformat(),
                    "last_resort": plan.last_resort,
                },
            )
        )

    # Last, so the guard positions above do not move; it commits or rolls back with the apply.
    statements.append(
        (
            (
                # Retries of the same message, earlier and later, answer the same question.
                "MATCH (:Run {id: $run})-[:RETRY_OF*0..]-(:Run)-[:PROPOSED]->(o:Plan) "
                "WHERE o.id <> $id AND coalesce(o.applied, false) = false "
                "AND o.superseded_by IS NULL "
                "SET o.superseded_by = $id, o.superseded_at = datetime($now)"
            ),
            {"run": plan.run_id, "id": plan_id, "now": stamp.isoformat()},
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
    "PlanClosed",
    "PlanExpired",
    "PlanNotApplicable",
    "PlanNotFound",
    "PlanSuperseded",
    "affected_people",
    "apply_plan",
    "cancel_plan",
    "close_at_from_rows",
    "household_zone",
    "is_joined",
    "is_outdated",
    "original_day",
    "plan_close_at",
    "plan_day",
    "plan_outdated",
    "plan_standing",
    "plan_state",
    "plan_status",
    "record_approval",
    "supersede_earlier",
    "who_may_decide_for",
]
