"""What happens after someone declines a plan (ADR-023 rule 2).

People involved are told, the run's next valid plan is offered, and when there is none the run is
asked again with the decline as a firm constraint, at most ``MAX_DECLINE_RETRIES`` times along the
chain of ``RETRY_OF`` runs. The count is read from the graph, so it survives a restart.
"""

import asyncio
import json
import logging
import unicodedata
from collections.abc import Callable
from dataclasses import dataclass

from ..agents.person import _discloses, _private_texts
from ..config import DECLINE_REASON_MAX_CHARS, MAX_DECLINE_RETRIES, MAX_LIMITS, MAX_PREFERENCES
from .apply import affected_people, plan_status
from .overrule import plan_changes, plan_involves, record_decline_overrule

log = logging.getLogger(__name__)

CLOSED_STATES = ("applied", "superseded", "cancelled", "closed")
CHAIN_DEPTH = 8


@dataclass(frozen=True)
class DeclineOutcome:
    next_plan_id: str | None
    retry_run_id: str | None
    gave_up: bool


@dataclass(frozen=True)
class DeclineView:
    next_plan_id: str | None
    retrying: bool
    gave_up: bool
    decliner_ids: tuple[str, ...]


@dataclass
class RerunHooks:
    """What the HTTP layer lends this module so it can start a run without importing the routes."""

    lock: asyncio.Lock
    busy: Callable[[], bool]
    ready: Callable[[], bool]
    has_reserved: Callable[[str], bool]
    reserve: Callable[[str, str | None, str], object]
    release: Callable[[object], None]
    start: Callable[..., None]
    agent_people: Callable[[], set[str]]


# ---- the reason ---------------------------------------------------------------------------


def clean_reason(raw: str | None) -> str | None:
    """Plain text: stripped, whitespace collapsed; control characters are refused (ValueError)."""
    if raw is None:
        return None
    for ch in raw:
        if unicodedata.category(ch).startswith("C") and not ch.isspace():
            raise ValueError("a reason cannot contain control characters")
    text = " ".join(raw.split())[:DECLINE_REASON_MAX_CHARS]
    return text or None


async def guard_reason(private_store, reason: str | None) -> str | None:
    """Drop a reason that repeats the decider's private notes; the decline itself stands."""
    if not reason or private_store is None:
        return reason
    constraints = await private_store.read(
        "MATCH (c:Constraint) RETURN c.alternatives_json AS alternatives_json, "
        "c.private_text AS private_text LIMIT 50",
        limit=50,
    )
    preferences = await private_store.read(
        f"MATCH (p:Preference) RETURN p.text AS text LIMIT {MAX_PREFERENCES}", limit=50
    )
    limits = await private_store.read(
        f"MATCH (l:Limit) RETURN l.text AS text LIMIT {MAX_LIMITS}", limit=50
    )
    memories = await private_store.read("MATCH (m:Memory) RETURN m.text AS text LIMIT 50", limit=50)
    secrets, _times = _private_texts(constraints, preferences, limits, memories)
    return None if any(_discloses(secret, reason) for secret in secrets) else reason


# ---- reading the state of a decline -------------------------------------------------------


async def _run_of(household, plan_id: str) -> str | None:
    rows = await household.read(
        "MATCH (r:Run)-[:PROPOSED]->(:Plan {id: $id}) RETURN r.id AS id", {"id": plan_id}
    )
    return rows[0]["id"] if rows else None


async def decliners(household, plan_id: str) -> list[str]:
    rows = await household.read(
        "MATCH (:Plan {id: $id})-[:APPROVED_BY]->(a:Approval {decision: 'decline'}) "
        "RETURN a.person_id AS id ORDER BY a.ts, a.person_id",
        {"id": plan_id},
    )
    return [row["id"] for row in rows]


async def ancestors(household, run_id: str) -> list[str]:
    rows = await household.read(
        f"MATCH (:Run {{id: $id}})-[:RETRY_OF*1..{CHAIN_DEPTH}]->(a:Run) RETURN DISTINCT a.id AS id",
        {"id": run_id},
    )
    return [row["id"] for row in rows]


async def retries_so_far(household, run_id: str) -> int:
    return len(await ancestors(household, run_id))


async def _children(household, run_id: str) -> list[dict]:
    return await household.read(
        "MATCH (n:Run)-[:RETRY_OF]->(:Run {id: $id}) RETURN n.id AS id, n.status AS status",
        {"id": run_id},
    )


async def next_plan_id(household, plan_id: str, now) -> str | None:
    """The run's other open plan with the lowest score that leaves the decliners' commitments alone."""
    run_id = await _run_of(household, plan_id)
    people = await decliners(household, plan_id)
    if run_id is None or not people:
        return None
    declined = await plan_changes(household, plan_id)
    rows = await household.read(
        "MATCH (:Run {id: $id})-[:PROPOSED]->(p:Plan) RETURN p.id AS id ORDER BY p.score, p.id",
        {"id": run_id},
    )
    for row in rows:
        if row["id"] == plan_id:
            continue
        state, _close = await plan_status(household, row["id"], now)
        if state != "open":
            continue
        changes = await plan_changes(household, row["id"])
        if any(plan_involves(person, declined, changes) for person in people):
            continue
        return row["id"]
    return None


async def decline_view(household, plan_id: str, now, *, busy: bool) -> DeclineView | None:
    """Where a declined plan stands, or None when the plan is not in a declined state."""
    state, _close = await plan_status(household, plan_id, now)
    if state in CLOSED_STATES or state == "open":
        return None
    rows = await household.read(
        "MATCH (p:Plan {id: $id}) RETURN p.rejected_for AS rejected_for", {"id": plan_id}
    )
    if state == "rejected" and (not rows or rows[0]["rejected_for"] != "declined"):
        return None
    people = await decliners(household, plan_id)
    if not people:
        return None
    nxt = await next_plan_id(household, plan_id, now)
    if nxt:
        return DeclineView(nxt, False, False, tuple(people))
    run_id = await _run_of(household, plan_id)
    children = await _children(household, run_id)
    if children:
        return DeclineView(
            None, any(c["status"] == "running" for c in children), False, tuple(people)
        )
    waiting = busy and await retries_so_far(household, run_id) < MAX_DECLINE_RETRIES
    return DeclineView(None, waiting, not waiting, tuple(people))


# ---- the constraints a re-run carries -----------------------------------------------------


async def chain_constraints(household, run_id: str) -> tuple[dict, dict]:
    """Every decline and overrule along the chain: person to commitment ids, person to reason."""
    ids = [run_id, *await ancestors(household, run_id)]
    rows = await household.read(
        "MATCH (a:Run) WHERE a.id IN $ids MATCH (a)-[:OVERRULED]->(o:Overrule) "
        "OPTIONAL MATCH (a)-[:HAS_MESSAGE]->(m:Message {id: o.message_id})-[:ABOUT]->(c:Commitment) "
        "RETURN o.person_id AS person, o.commitment_ids_json AS ids, o.reason AS reason, "
        "c.id AS commitment ORDER BY o.ts",
        {"ids": ids},
    )
    overrules: dict[str, set[str]] = {}
    reasons: dict[str, str] = {}
    for row in rows:
        found = set(json.loads(row["ids"])) if row["ids"] else set()
        if row["commitment"]:
            found.add(row["commitment"])
        overrules.setdefault(row["person"], set()).update(found)
        if row["reason"]:
            reasons[row["person"]] = row["reason"]
    return overrules, reasons


async def _disruption(household, run_id: str) -> tuple[str, str | None] | None:
    rows = await household.read(
        "MATCH (:Run {id: $id})-[:TRIGGERED_BY]->(d:Disruption) "
        "RETURN d.text AS text, d.reported_by AS reported_by",
        {"id": run_id},
    )
    return (rows[0]["text"], rows[0]["reported_by"]) if rows else None


# ---- telling people -----------------------------------------------------------------------


async def recipients(household, plan_id: str, run_id: str) -> list[str]:
    """The plan's affected people and the run's reporter, once each."""
    people = set(await affected_people(household, plan_id))
    found = await _disruption(household, run_id)
    if found and found[1]:
        exists = await household.read(
            "MATCH (p:Person {id: $id}) RETURN p.id AS id", {"id": found[1]}
        )
        if exists:
            people.add(found[1])
    return sorted(people)


def _publish(state, people, event) -> None:
    try:
        state.notifier.publish(people, event)
    except Exception:
        log.exception("decline notification failed")


# ---- the retry ----------------------------------------------------------------------------


async def start_retry(
    state, run_id: str, plan_id: str, person_id: str, reason: str | None, hooks: RerunHooks
) -> str | None:
    """Start at most one re-run of ``run_id`` with the decline as a firm constraint.

    Returns the new run's id, or None when a precondition fails: the plan is closed or gone, the
    run already has a re-run, the retries are used up, another run is in progress, the daily
    allowance or provider is unavailable, or the run already has an applied plan.
    """
    household = state.household
    now = state.onboarding.household_now()
    async with hooks.lock:
        status, _close = await plan_status(household, plan_id, now)
        if status in CLOSED_STATES:
            return None
        if hooks.has_reserved(run_id) or await _children(household, run_id):
            return None
        if await retries_so_far(household, run_id) >= MAX_DECLINE_RETRIES:
            return None
        if hooks.busy() or not hooks.ready():
            return None
        found = await _disruption(household, run_id)
        if found is None:
            return None
        text, reporter = found
        record = hooks.reserve(text, reporter, run_id)
        try:
            await record_decline_overrule(household, run_id, person_id, plan_id, reason)
            overrules, reasons = await chain_constraints(household, run_id)
        except Exception:
            hooks.release(record)
            log.exception("could not record the decline for run %s", run_id)
            return None
        with_agents = hooks.agent_people()
        forced = {p: ids for p, ids in overrules.items() if p in with_agents}
        excluded = {p: ids for p, ids in overrules.items() if p not in with_agents}
        try:
            hooks.start(record, text, reporter, forced, reasons, excluded, run_id)
        except Exception:
            hooks.release(record)
            log.exception("could not start the re-run for run %s", run_id)
            return None
        return record.run_id


async def handle_decline(
    state,
    plan_id: str,
    person_id: str,
    reason: str | None,
    *,
    hooks: RerunHooks,
    fresh: bool = True,
) -> DeclineOutcome:
    """The only thing the approve route calls after a decline has been stored.

    ``fresh`` is false for a repeat of the same decline: nothing is announced and no re-run starts.
    """
    household = state.household
    now = state.onboarding.household_now()
    if reason:
        await household.write(
            "MATCH (:Plan {id: $plan})-[:APPROVED_BY]->(a:Approval {person_id: $person}) "
            "SET a.reason = $reason",
            {"plan": plan_id, "person": person_id, "reason": reason},
        )
    run_id = await _run_of(household, plan_id)
    people = await recipients(household, plan_id, run_id)
    if fresh:
        _publish(
            state,
            people,
            {
                "kind": "plan_declined",
                "run_id": run_id,
                "plan_id": plan_id,
                "person_id": person_id,
            },
        )
    nxt = await next_plan_id(household, plan_id, now)
    if nxt:
        return DeclineOutcome(nxt, None, False)
    retry_run = None
    if fresh:
        retry_run = await start_retry(state, run_id, plan_id, person_id, reason, hooks)
    view = await decline_view(household, plan_id, now, busy=hooks.busy())
    gave_up = bool(view and view.gave_up)
    if gave_up and fresh:
        _publish(state, people, {"kind": "run_updated", "run_id": run_id, "plan_id": plan_id})
    return DeclineOutcome(None, retry_run, gave_up)


async def retry_waiting(state, hooks: RerunHooks) -> None:
    """Run the re-runs that had to wait for another run to finish."""
    household = state.household
    now = state.onboarding.household_now()
    rows = await household.read(
        "MATCH (r:Run {mode: 'graph'})-[:PROPOSED]->(p:Plan)-[:APPROVED_BY]->(a:Approval "
        "{decision: 'decline'}) WHERE coalesce(p.applied, false) = false "
        "AND p.superseded_by IS NULL AND p.cancelled_at IS NULL "
        "RETURN r.id AS run_id, p.id AS plan_id, a.person_id AS person, a.reason AS reason "
        "ORDER BY a.ts LIMIT 20"
    )
    seen = set()
    for row in rows:
        if row["run_id"] in seen:
            continue
        seen.add(row["run_id"])
        try:
            if await next_plan_id(household, row["plan_id"], now):
                continue
            await start_retry(
                state, row["run_id"], row["plan_id"], row["person"], row["reason"], hooks
            )
        except Exception as exc:  # noqa: BLE001 - one bad plan must not stop the others
            log.warning("retry for plan %s failed: %s", row["plan_id"], type(exc).__name__)
