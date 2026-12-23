"""Household-only family timeline and post-plan approval cards."""

import json
from datetime import UTC, datetime
from uuid import uuid4
from zoneinfo import ZoneInfo

from .planning.apply import (
    PlanNotFound,
    affected_people,
    plan_outdated,
    plan_standing,
    plan_status,
    who_may_decide_for,
)
from .planning.decline import decline_view
from .planning.score import cover_counts

CLEAR = "Good news: nothing else breaks. Change {title} in your calendar and you’re done."
NO_FIX = "We couldn't find a fix for {title} yet. It still needs someone."
UNCLEAR = "We couldn't finish this one. Name the plan and the new time, or try again in a minute."
NO_LONGER_FITS = "The calendars changed, so this plan no longer fits."
PRACTICE = (
    "wegotchu is still in practice mode, so it can't find real fixes yet. "
    "The person who set it up needs to add an AI key."
)
INTERRUPTED = "That run was interrupted by a restart. Ask again."
GAVE_UP = "We couldn't find a fix everyone agrees to. Talk it through."
RETRYING = "Looking for another fix."
TRIED_AGAIN = "That one didn't work for everyone, so we tried again."


def instant(value):
    return value if isinstance(value, datetime) else datetime.fromisoformat(str(value))


def stamp(value):
    return instant(value).isoformat()


# For names in history only; a former person is never offered or asked.
ANY_PERSON = "WHERE p:Person OR p:FormerPerson"


def _and(parts: list[str]) -> str:
    """ "A", "A and B", "A, B and C"."""
    head = ", ".join(parts[:-1])
    return f"{head} and {parts[-1]}" if head else "".join(parts)


async def post_message(household, person_id, text):
    people = await household.read(
        "MATCH (p:Person {id: $id}) RETURN p.name AS name", {"id": person_id}
    )
    message = {
        "id": uuid4().hex,
        "person_id": person_id,
        "name": people[0]["name"],
        "text": text,
        "ts": datetime.now(UTC).isoformat(),
    }
    await household.write(
        "CREATE (:ChatMessage {id: $id, person_id: $person_id, text: $text, ts: datetime($ts)})",
        {key: value for key, value in message.items() if key != "name"},
    )
    return message


async def _declined_summary(household, run_id, plans, now, busy):
    """One line for a run whose plan was declined: another option, a retry, or talk it through."""
    declined = await household.read(
        "MATCH (:Run {id: $id})-[:PROPOSED]->(p:Plan)-[:APPROVED_BY]->(:Approval {decision: 'decline'}) "
        "RETURN DISTINCT p.id AS id",
        {"id": run_id},
    )
    declined_ids = {row["id"] for row in declined}
    for plan in plans:
        if plan["applied"] or plan["id"] not in declined_ids:
            continue
        try:
            view = await decline_view(household, plan["id"], now, busy=busy)
        except json.JSONDecodeError:
            continue  # an unreadable stored change costs this line only
        if view is None:
            continue
        names = await household.read(
            f"MATCH (p {{id: $id}}) {ANY_PERSON} RETURN p.name AS name",
            {"id": view.decliner_ids[0]},
        )
        name = names[0]["name"] if names else view.decliner_ids[0]
        if view.next_plan_id:
            return f"{name} can't this time. Here is another option."
        if view.gave_up:
            return GAVE_UP
        if view.retrying:
            return RETRYING
        return TRIED_AGAIN
    return None


def _dated(title: str, start, now) -> str:
    """The title with its day, when that is not ``now``'s."""
    if now is None or start is None:
        return title
    at = instant(start)
    if at.date() == now.astimezone(at.tzinfo).date():
        return title
    return f"{title}, {day_time(at, now)}"


async def _broken_title(household, run_id, now=None) -> str | None:
    """The first broken commitment's title, else the trigger's (as stored, so private stays Busy)."""
    broke = (
        "MATCH (:Run {id: $id})-[b:BROKE]->(c) WHERE c:Commitment OR c:RemovedCommitment "
        "RETURN c.title AS title, c.start AS start "
        "ORDER BY CASE b.reason WHEN 'needs_cover' THEN 0 ELSE 1 END, b.hop, c.id LIMIT 1"
    )
    trigger = (
        "MATCH (:Run {id: $id})-[:TRIGGERED_BY]->(:Disruption)-[:AFFECTS]->(c) "
        "WHERE c:Commitment OR c:RemovedCommitment "
        "RETURN c.title AS title, c.start AS start LIMIT 1"
    )
    for query in (broke, trigger):
        rows = await household.read(query, {"id": run_id})
        if rows:
            return _dated(rows[0]["title"], rows[0]["start"], now)
    return None


async def _clear_title(household, run_id, now=None) -> str | None:
    """The trigger's title when the run knows its trigger and found nothing broken."""
    rows = await household.read(
        "MATCH (r:Run {id: $id})-[:TRIGGERED_BY]->(:Disruption)-[:AFFECTS]->(c) "
        "WHERE c:Commitment OR c:RemovedCommitment "
        "OPTIONAL MATCH (r)-[b:BROKE]->() "
        "RETURN c.title AS title, c.start AS start, count(b) AS broken LIMIT 1",
        {"id": run_id},
    )
    if not rows or rows[0]["broken"]:
        return None
    title = "it" if rows[0]["title"] == "Busy" else rows[0]["title"]
    return _dated(title, rows[0]["start"], now)


async def _helper(household, plan_id, now) -> tuple[dict, str] | None:
    """Who a last resort leans on and what they are asked to take."""
    rows = await household.read(
        "MATCH (:Plan {id: $id})-[:HAS_CHANGE]->(change:Change {kind: 'reassign'}) "
        "MATCH (c:Commitment {id: change.commitment_id}) "
        "RETURN change.to_value AS to_value, c.title AS title, c.start AS start",
        {"id": plan_id},
    )
    for row in rows:
        person_id = json.loads(row["to_value"])["to_person_id"]
        people = await household.read(
            "MATCH (p {id: $id}) WHERE p:Person OR p:FormerPerson RETURN p.name AS name",
            {"id": person_id},
        )
        if people:
            person = {"person_id": person_id, "name": people[0]["name"]}
            return person, _dated(row["title"], row["start"], now)
    return None


async def _plan_summary(household, plans, title, now) -> str:
    """The sentence for a finished run with plans, from the real state of the best one."""
    seen = [s for plan in plans if (s := await plan_standing(household, plan["id"], now))]
    if not seen:
        return NO_FIX.format(title=title)
    state, outdated = seen[0]
    if state == "cancelled":
        return f"That plan was cancelled. {title} still needs someone."
    if not any(s == "open" and not old for s, old in seen):
        if state == "closed":
            return f"It's too late for this plan. {title} still needs someone."
        if state == "superseded" or outdated:
            return NO_LONGER_FITS
    if plans[0].get("last_resort") and (helper := await _helper(household, plans[0]["id"], now)):
        person, asked = helper
        return (
            f"Nobody else can take {asked}, so we're asking {person['name']}, "
            "who has helped a lot lately."
        )
    return f"We've got {title}. Here's a fix that works for everyone."


async def _run_item(household, row, now=None, busy=False, practice=False):
    plans = await household.read(
        "MATCH (:Run {id: $id})-[:PROPOSED]->(p:Plan) "
        "OPTIONAL MATCH (p)-[rejection:REJECTED_FOR]->() "
        "RETURN p.id AS id, p.score AS score, p.valid AS valid, p.applied AS applied, "
        "p.rejected_for AS rejected_for, p.last_resort AS last_resort, "
        "count(rejection) AS rejected ORDER BY p.score, p.id",
        {"id": row["run_id"]},
    )
    eligible = [p for p in plans if p["valid"] and not p["rejected_for"] and not p["rejected"]]
    status = row.get("status") or "done"
    summary, practice_run, clear = None, False, False
    if status == "interrupted":
        summary = INTERRUPTED
        eligible = []
    elif status == "error" and row.get("note"):
        summary = row["note"]
        eligible = []
    elif status != "running":
        declined = await _declined_summary(household, row["run_id"], plans, now, busy)
        if any(p["applied"] for p in plans):
            summary = "Calendars are updated."
            stretched = next((p for p in plans if p["applied"] and p.get("last_resort")), None)
            if stretched and (helper := await _helper(household, stretched["id"], now)):
                summary += f" {helper[0]['name']} stepped in again. Who can take the next one?"
        elif declined and status == "done":
            summary = declined
        elif (
            status == "done"
            and not eligible
            and (good := await _clear_title(household, row["run_id"], now))
        ):
            summary, clear = CLEAR.format(title=good), True
        elif practice and not eligible:
            summary, practice_run = PRACTICE, True
        else:
            title = await _broken_title(household, row["run_id"], now)
            if status == "done" and eligible:
                summary = await _plan_summary(household, eligible, title or "this plan", now)
            elif status == "done" and title:
                summary = NO_FIX.format(title=title)
            else:
                summary = UNCLEAR
    return {
        "kind": "run",
        "run_id": row["run_id"],
        "reporter_id": row.get("reporter_id"),
        "reporter_name": row.get("reporter_name"),
        "text": row["text"],
        "ts": stamp(row["ts"]),
        "status": status,
        "summary": summary,
        "plan_ids": [p["id"] for p in eligible],
        "retry": bool(row.get("retry")),
        "practice": practice_run,
        "clear": clear,
    }


async def timeline(household, records, *, before=None, limit=30, now=None, practice=False):
    cursor = instant(before) if before else None
    params = {"before": cursor.isoformat() if cursor else None, "limit": limit + 1}
    messages = await household.read(
        "MATCH (m:ChatMessage) WHERE ($before IS NULL OR m.ts < datetime($before)) "
        f"OPTIONAL MATCH (p {{id: m.person_id}}) {ANY_PERSON} "
        "RETURN m.id AS id, m.person_id AS person_id, p.name AS name, m.text AS text, m.ts AS ts "
        "ORDER BY m.ts DESC, m.id DESC LIMIT $limit",
        params,
    )
    runs = await household.read(
        "MATCH (r:Run {mode: 'graph'})-[:TRIGGERED_BY]->(d:Disruption) "
        "WHERE ($before IS NULL OR r.started_at < datetime($before)) "
        f"OPTIONAL MATCH (p {{id: d.reported_by}}) {ANY_PERSON} "
        "OPTIONAL MATCH (r)-[parent:RETRY_OF]->(:Run) "
        "RETURN r.id AS run_id, d.reported_by AS reporter_id, p.name AS reporter_name, "
        "d.text AS text, r.started_at AS ts, r.status AS status, r.note AS note, "
        "count(parent) > 0 AS retry "
        "ORDER BY r.started_at DESC, r.id DESC LIMIT $limit",
        params,
    )
    by_run = {row["run_id"]: row for row in runs}
    people = None
    for record in records.values():
        if not hasattr(record, "text") or getattr(record, "mode", "graph") == "baseline":
            continue
        started = instant(record.started_at)
        if cursor and started >= cursor:
            continue
        if people is None:
            rows = await household.read(f"MATCH (p) {ANY_PERSON} RETURN p.id AS id, p.name AS name")
            people = {row["id"]: row["name"] for row in rows}
        # A running retry has no RETRY_OF edge yet; its record already names the parent.
        parent = getattr(record, "retry_of", None) or getattr(record, "overrule_of", None)
        retry = bool(parent) or by_run.get(record.run_id, {}).get("retry")
        by_run[record.run_id] = {
            "retry": retry,
            "run_id": record.run_id,
            "reporter_id": record.reporter_id,
            "reporter_name": people.get(record.reporter_id),
            "text": record.text,
            "ts": started,
            "status": getattr(record, "status", "done" if record.finished else "running"),
            "note": getattr(record, "note", None),
        }
    candidates = [{"kind": "message", **row, "ts": stamp(row["ts"])} for row in messages]
    candidates.extend({"kind": "run", **row, "ts": stamp(row["ts"])} for row in by_run.values())
    candidates.sort(
        key=lambda row: (instant(row["ts"]), row.get("id", row.get("run_id"))), reverse=True
    )
    more = len(candidates) > limit
    page = candidates[:limit]
    items = []
    busy = any(not getattr(record, "finished", True) for record in records.values())
    for row in reversed(page):
        if row["kind"] == "run":
            row = await _run_item(household, row, now, busy, practice)
        items.append(row)
    return {"items": items, "next_before": items[0]["ts"] if more else None}


def _change_title(row: dict, zone: ZoneInfo, now: datetime | None) -> str:
    """The changed event's title, with its own day when that is not today."""
    if now is None:
        return row["title"]
    start = row["original"].get("start") or row["start"]
    return _dated(row["title"], instant(start).astimezone(zone), now)


def _clock(value, zone: ZoneInfo, now: datetime | None) -> str:
    at = instant(value).astimezone(zone)
    return day_time(at, now) if now else f"{at:%H:%M}"


def _change_sentence(
    row: dict, names: dict, zone: ZoneInfo, now: datetime | None = None
) -> str | None:
    """One change in the third person: the wording the card summary and `others` share."""
    title, change = _change_title(row, zone, now), row["change"]
    if row["kind"] == "reassign":
        return f"{names.get(change['to_person_id'], change['to_person_id'])} takes {title}"
    if row["kind"] == "move":
        return f"{title} moves to {_clock(change['new_start'], zone, now)}"
    if row["kind"] == "drop":
        return f"{title} is dropped"
    return None


def _change_lines(
    changes: list[dict], viewer_id: str, names: dict, zone: ZoneInfo, now: datetime | None = None
) -> tuple[str | None, list[str]]:
    """Split a plan's changes into what the viewer does and what everyone else does."""
    mine, others = [], []
    for row in changes:
        title, change = _change_title(row, zone, now), row["change"]
        owner = row["original"].get("owner_id") or row["owner_id"]
        line = None
        if row["kind"] == "reassign" and change.get("to_person_id") == viewer_id:
            at = instant(change.get("new_start") or row["start"]).astimezone(zone)
            if now is None or at.date() == now.astimezone(zone).date():
                line = f"Take {row['title']} at {at:%H:%M}"
            else:
                line = f"Take {row['title']}, {day_time(at, now)}"
        elif owner == viewer_id and row["kind"] == "reassign":
            to = change["to_person_id"]
            line = f"Hand {title} to {names.get(to, to)}"
        elif owner == viewer_id and row["kind"] == "move":
            line = f"Move {title} to {_clock(change['new_start'], zone, now)}"
        elif owner == viewer_id and row["kind"] == "drop":
            line = f"Skip {title}"
        if line:
            mine.append(line)
        elif sentence := _change_sentence(row, names, zone, now):
            others.append(sentence)
    return (". ".join(mine) or None), others


def _card_title(
    changes: list[dict], viewer_id: str, names: dict, *, applied: bool, zone=None, now=None
) -> str:
    """The card asks the viewer only what the plan asks of them; once applied it says what is covered."""
    if applied:
        covered = next((row for row in changes if row["kind"] == "reassign"), None)
        if not changes:
            return "Here's the fix"
        return f"{_change_title(covered or changes[0], zone, now)} is covered"
    for row in changes:
        if row["kind"] == "reassign" and row["change"].get("to_person_id") == viewer_id:
            return f"You take {_change_title(row, zone, now)}"
    for row in changes:
        owner = row["original"].get("owner_id") or row["owner_id"]
        if owner != viewer_id:
            continue
        if row["kind"] == "move":
            return f"You move {_change_title(row, zone, now)}"
        if row["kind"] == "drop":
            return f"You skip {_change_title(row, zone, now)}"
    return "Here's the fix"


def inbox_text(row: dict, viewer_id: str, zone: ZoneInfo, now: datetime | None = None) -> dict:
    """The card's own wording for one inbox row (a `_notification_plans` row), for one viewer.

    One unreadable plan must not break the whole inbox: a change without the key its kind needs
    is left out, and a row that still cannot be read gives the empty wording."""
    names = {p["id"]: p["name"] for p in row["people"]}
    reporter = next((r for r in row["reporters"] if r), None)
    text = {"title": "Here's the fix", "summary": "", "mine": None}
    taker = None
    try:
        by_id = {
            c["id"]: c for c in row["changes"] if c["id"] is not None and c["title"] is not None
        }
        changes = []
        for _, c in sorted(by_id.items()):
            change = json.loads(c["change"] or "{}") or {}
            needs = {"reassign": "to_person_id", "move": "new_start"}.get(c["kind"])
            if needs and not change.get(needs):
                continue
            changes.append(
                {
                    "title": c["title"],
                    "owner_id": c["owner_id"],
                    "start": c["start"],
                    "kind": c["kind"],
                    "original": json.loads(c["original"] or "{}") or {},
                    "change": change,
                }
            )
        sentences = [_change_sentence(c, names, zone, now) for c in changes]
        text = {
            "title": _card_title(
                changes, viewer_id, names, applied=bool(row["applied"]), zone=zone, now=now
            ),
            "summary": _and([s for s in sentences if s]),
            "mine": _change_lines(changes, viewer_id, names, zone, now)[0],
        }
        taker = next(
            (c["change"]["to_person_id"] for c in changes if c["kind"] == "reassign"), None
        )
    except (KeyError, ValueError, TypeError, AttributeError):
        text, taker = {"title": "Here's the fix", "summary": "", "mine": None}, None
    return {
        **text,
        "reporter_id": reporter,
        "reporter_name": names.get(reporter),
        "taker_id": taker,
        "taker_name": names.get(taker),
    }


def day_time(at: datetime, now: datetime) -> str:
    """ "09:00" today, "Thu 09:00" within six days, else "9 Jan 09:00", as the app writes it."""
    days = (at.date() - now.astimezone(at.tzinfo).date()).days
    if not days:
        return f"{at:%H:%M}"
    day = f"{at:%a}" if 0 < days <= 6 else f"{at.day} {at:%b}"
    return f"{day} {at:%H:%M}"


async def plan_card(
    household,
    plan_id,
    viewer_id,
    *,
    zone=None,
    now: datetime | None = None,
    signed_in: set[str] | None = None,
    busy: bool = False,
):
    """The approval card for one viewer. ``now`` drives the close check; ``signed_in`` (people
    with a live token) lets the card say who may decide for an adult who has not joined."""
    zone = zone or ZoneInfo("America/Los_Angeles")
    rows = await household.read(
        "MATCH (r:Run)-[:PROPOSED]->(p:Plan {id: $id}) "
        "RETURN r.id AS run_id, p.valid AS valid, p.applied AS applied, "
        "p.superseded_by AS superseded_by, p.cancelled_by AS cancelled_by, "
        "p.last_resort AS last_resort",
        {"id": plan_id},
    )
    if not rows:
        raise PlanNotFound(plan_id)
    plan = rows[0]
    state, close_at = await plan_status(household, plan_id, now)
    people_rows = await household.read(
        f"MATCH (p) {ANY_PERSON} RETURN p.id AS id, p.name AS name, p.has_agent AS has_agent"
    )
    names = {row["id"]: row["name"] for row in people_rows}
    has_agent = {row["id"]: bool(row["has_agent"]) for row in people_rows}
    affected = await affected_people(household, plan_id)
    approval_rows = await household.read(
        "MATCH (:Plan {id: $id})-[:APPROVED_BY]->(a:Approval) "
        "WITH a ORDER BY a.ts, a.person_id "
        "RETURN a.person_id AS person_id, a.decision AS decision, a.decided_by AS decided_by, "
        "a.reason AS reason",
        {"id": plan_id},
    )
    decisions = {row["person_id"]: row["decision"] for row in approval_rows}
    changes = await household.read(
        "MATCH (:Plan {id: $id})-[:HAS_CHANGE]->(change:Change) "
        "OPTIONAL MATCH (live:Commitment {id: change.commitment_id}) "
        "OPTIONAL MATCH (gone:RemovedCommitment {id: change.commitment_id}) "
        "WITH change, coalesce(live, gone) AS c WHERE c IS NOT NULL "
        "WITH change, c ORDER BY change.id "
        "RETURN c.id AS id, c.title AS title, c.owner_id AS owner_id, c.start AS start, c.end AS end, "
        "change.kind AS kind, change.from_value AS original, change.to_value AS change",
        {"id": plan_id},
    )
    for row in changes:
        row["original"] = json.loads(row["original"] or "{}")
        row["change"] = json.loads(row["change"])
    summary = [line for row in changes if (line := _change_sentence(row, names, zone, now))]
    mine, others = _change_lines(changes, viewer_id, names, zone, now)
    outdated = await plan_outdated(household, plan_id, state)
    open_for_decisions = state in ("open", "declined") and not outdated
    decide_for, can_answer = [], False
    if signed_in is not None and open_for_decisions:
        for person in affected:
            if person in decisions:
                continue
            joined = person in signed_in and has_agent.get(person, False)
            deciders = set() if joined else await who_may_decide_for(household, signed_in, person)
            can_answer = can_answer or joined or bool(deciders)
            if person != viewer_id and viewer_id in deciders:
                decide_for.append({"person_id": person, "name": names.get(person, person)})
        can_answer = can_answer or all(person in decisions for person in affected)
    closes_text = day_time(close_at.astimezone(zone), now or datetime.now(zone))
    status_text = None
    if state == "closed":
        status_text = "No answer came in time. This plan is closed."
    elif state == "open" and not outdated and signed_in is not None and not can_answer:
        status_text = (
            f"No one in this household can answer for this plan. It closes at {closes_text}."
        )

    def approval_row(row):
        decider = row["decided_by"]
        name = names.get(row["person_id"], row["person_id"])
        return {
            **row,
            "name": name,
            "decided_by_name": names.get(decider, decider) if decider else None,
            "note": f"{names.get(decider, decider)} decided for {name}" if decider else None,
        }

    recorded = [approval_row(row) for row in approval_rows]
    pending = [
        {
            "person_id": person,
            "name": names.get(person, person),
            "decision": None,
            "decided_by": None,
            "decided_by_name": None,
            "note": None,
            "reason": None,
        }
        for person in affected
        if person not in decisions
    ]
    card = {
        "plan_id": plan_id,
        "run_id": plan["run_id"],
        "title": _card_title(
            changes, viewer_id, names, applied=bool(plan["applied"]), zone=zone, now=now
        ),
        "summary": _and(summary),
        "mine": mine,
        "others": others,
        "steps": [],
        "checked": bool(plan["valid"]),
        "fairness": None,
        "approvals": recorded + pending,
        "my_decision": decisions.get(viewer_id),
        "decide_for": decide_for,
        "can_approve": viewer_id in affected and open_for_decisions and viewer_id not in decisions,
        "ready_to_apply": open_for_decisions
        and bool(affected)
        and all(decisions.get(person) == "approve" for person in affected),
        "state": state,
        "outdated": outdated,
        "applied": state == "applied",
        "superseded": state == "superseded",
        "superseded_by": plan["superseded_by"],
        "cancelled": state == "cancelled",
        "cancelled_by_name": names.get(plan["cancelled_by"], plan["cancelled_by"])
        if state == "cancelled" and plan["cancelled_by"]
        else None,
        "can_cancel": viewer_id in affected and open_for_decisions,
        "closed": state == "closed",
        "expired": state == "closed",
        "closes_at": close_at.astimezone(zone).isoformat(),
        "closes_text": closes_text,
        "status_text": status_text,
        "next_plan_id": None,
        "retrying": False,
        "gave_up": False,
        "last_resort": bool(plan["last_resort"]),
        "last_resort_person": None,
    }
    if plan["last_resort"] and (helper := await _helper(household, plan_id, now)):
        card["last_resort_person"] = helper[0]
    try:
        view = await decline_view(household, plan_id, now, busy=busy)
    except json.JSONDecodeError:
        view = None  # an unreadable sibling plan: this card goes without the next step
    if view:
        card.update(next_plan_id=view.next_plan_id, retrying=view.retrying, gave_up=view.gave_up)
    if viewer_id not in affected or not changes:
        return card
    first_start = next(
        (row["original"].get("start") for row in changes if row["original"].get("start")),
        changes[0]["start"],
    )
    day = instant(first_start).astimezone(zone).date()
    covered, total = await cover_counts(household, viewer_id, day)
    card["fairness"] = {"covered": covered, "of": total}
    commitments = await household.read(
        "MATCH (c:Commitment) OPTIONAL MATCH (c)-[:AT]->(l:Location) "
        "RETURN c.id AS id, c.title AS title, c.owner_id AS owner_id, c.start AS start, c.end AS end, "
        "l.id AS location_id, l.name AS location_name ORDER BY c.start, c.id"
    )
    changed = {row["id"]: row for row in changes}
    own = []
    for event in commitments:
        row = changed.get(event["id"])
        change = row["change"] if row else {}
        if change.get("kind") == "drop":
            continue
        event["owner_id"] = change.get("to_person_id") or event["owner_id"]
        event["start"] = instant(change.get("new_start") or event["start"]).astimezone(zone)
        event["end"] = instant(change.get("new_end") or event["end"]).astimezone(zone)
        if event["owner_id"] == viewer_id and event["start"].date() == day:
            event["changed"] = row is not None
            event["original_start"] = row["original"].get("start") if row else None
            event["moved"] = row and row["kind"] == "move"
            own.append(event)
    own.sort(key=lambda row: (row["start"], row["id"]))
    changed_indices = [i for i, row in enumerate(own) if row["changed"]]
    if not changed_indices:
        return card
    own = own[min(changed_indices) : max(changed_indices) + 1]
    travel = await household.read(
        "MATCH (a:Location)-[t:TRAVEL]->(b:Location) RETURN a.id AS a, b.id AS b, t.minutes AS minutes"
    )
    travel_by_pair = {(row["a"], row["b"]): row["minutes"] for row in travel}
    previous = None
    for event in own:
        if previous and previous["location_id"] != event["location_id"]:
            minutes = travel_by_pair.get((previous["location_id"], event["location_id"]))
            if minutes is not None and previous["location_name"] and event["location_name"]:
                card["steps"].append(
                    {
                        "time": f"{previous['end']:%H:%M}",
                        "text": f"{previous['location_name']} to {event['location_name']}, {minutes} min",
                    }
                )
        text = event["title"]
        if event["moved"] and event["original_start"]:
            text += f", was {instant(event['original_start']).astimezone(zone):%H:%M}"
        card["steps"].append({"time": f"{event['start']:%H:%M}", "text": text})
        previous = event
    return card
