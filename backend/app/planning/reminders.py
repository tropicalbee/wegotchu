"""One reminder, an hour before a plan closes, to the people who have not answered yet."""

import asyncio
import json
import logging
from datetime import datetime, timedelta

from ..config import PLAN_REMINDER_CHECK_S, PLAN_REMINDER_MINUTES
from ..graph.actor import LANE_BACKGROUND
from .apply import (
    affected_people,
    close_at_from_rows,
    household_zone,
    plan_outdated,
    plan_status,
)

log = logging.getLogger(__name__)

# Plans of the newest runs only; older ones are closed long ago and are never pruned.
SCAN_LIMIT = 200


async def _remind(household, notifier, now: datetime, row: dict, zone) -> int:
    """Remind one plan if it is inside its last hour; 1 when it was reminded."""
    window = timedelta(minutes=PLAN_REMINDER_MINUTES)
    trigger = row["trigger_start"]
    close_at = close_at_from_rows(
        [json.loads(value or "{}") for value in row["originals"]],
        row["started_at"],
        zone,
        datetime.fromisoformat(str(trigger)).date() if trigger else None,
    )
    if not close_at - window <= now < close_at:
        return 0
    state, _close = await plan_status(household, row["plan_id"], now)
    if state != "open" or await plan_outdated(household, row["plan_id"], state):
        return 0
    await household.write(
        "MATCH (p:Plan {id: $id}) WHERE p.reminded_at IS NULL SET p.reminded_at = datetime($now)",
        {"id": row["plan_id"], "now": now.isoformat()},
    )
    decided = await household.read(
        "MATCH (:Plan {id: $id})-[:APPROVED_BY]->(a:Approval) RETURN a.person_id AS person",
        {"id": row["plan_id"]},
    )
    answered = {item["person"] for item in decided}
    waiting = [
        person
        for person in await affected_people(household, row["plan_id"])
        if person not in answered
    ]
    notifier.publish(
        waiting,
        {"kind": "approval_reminder", "run_id": row["run_id"], "plan_id": row["plan_id"]},
    )
    return 1


async def send_due_reminders(household, notifier, now: datetime) -> int:
    """Remind each open plan inside its last hour once; return how many plans were reminded.

    The plan is marked before anything is published, so a crash can lose a reminder but never
    send one twice.
    """
    # One query with what the close time needs; only plans in their last hour are looked at again.
    plans = await household.read(
        "MATCH (r:Run {mode: 'graph'})-[:PROPOSED]->(p:Plan) "
        "WHERE coalesce(p.applied, false) = false AND p.cancelled_at IS NULL "
        "AND p.superseded_by IS NULL AND p.reminded_at IS NULL "
        "WITH r, p ORDER BY r.started_at DESC, p.id LIMIT $limit "
        "OPTIONAL MATCH (p)-[:HAS_CHANGE]->(c:Change) "
        "WITH r, p, collect(c.from_value) AS originals "
        "OPTIONAL MATCH (r)-[:TRIGGERED_BY]->(:Disruption)-[:AFFECTS]->(t:Commitment) "
        "RETURN p.id AS plan_id, r.id AS run_id, r.started_at AS started_at, originals, "
        "t.start AS trigger_start",
        {"limit": SCAN_LIMIT},
        lane=LANE_BACKGROUND,
    )
    if not plans:
        return 0
    zone = await household_zone(household)
    reminded = 0
    for row in plans:
        try:
            reminded += await _remind(household, notifier, now, row, zone)
        except Exception as exc:  # noqa: BLE001 - one bad plan must not stop the others
            # Class name only: the message of a parse error can quote the plan.
            log.warning("reminder for plan %s failed: %s", row["plan_id"], type(exc).__name__)
    return reminded


async def plan_reminder_loop(state, *, sleep=asyncio.sleep, interval_s=PLAN_REMINDER_CHECK_S):
    """Run ``send_due_reminders`` every ``interval_s`` seconds for the life of the app."""
    while True:
        try:
            await send_due_reminders(
                state.household, state.notifier, state.onboarding.household_now()
            )
        except asyncio.CancelledError:
            raise
        except Exception:
            log.exception("plan reminder pass failed")
        await sleep(interval_s)
