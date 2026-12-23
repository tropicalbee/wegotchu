"""Expand calendar occurrences into stable, timezone-aware records."""

from collections.abc import Mapping
from dataclasses import dataclass, replace
from datetime import UTC, date, datetime, timedelta
from zoneinfo import ZoneInfo

import recurring_ical_events
from icalendar import Calendar, Event, Timezone, vDuration

from ..config import DEFAULT_EVENT_MINUTES, MAX_CALENDAR_EVENTS, MAX_RRULE_COUNT, MAX_RRULE_STEPS
from ..graph.visibility import reveal


class TooManyRepeats(ValueError):
    """Expanding the calendar's repeating events would take too long."""


@dataclass(frozen=True)
class CommitmentRecord:
    id: str
    uid: str
    title: str
    start: datetime
    end: datetime
    location_name: str
    owner_id: str
    source: str = "ics"
    visibility: str = "shared"
    version: int = 1
    kind: str = "event"


def _check_expansion_bounds(calendar: Calendar, window_end: date) -> None:
    events = calendar.walk("VEVENT")
    if len(events) > MAX_CALENDAR_EVENTS:
        raise TooManyRepeats("calendar is too large to expand")
    total_steps = 0
    periods = {"DAILY": 1, "WEEKLY": 7, "MONTHLY": 28, "YEARLY": 365}
    for event in events:
        rules = event.get("RRULE", [])
        if not isinstance(rules, list):
            rules = [rules]
        for rule in rules:
            if (
                any(
                    str(freq).upper() in {"SECONDLY", "MINUTELY", "HOURLY"}
                    for freq in rule.get("FREQ", [])
                )
                or "BYSECOND" in rule
                or "BYMINUTE" in rule
                or any(int(count) > MAX_RRULE_COUNT for count in rule.get("COUNT", []))
            ):
                raise TooManyRepeats("calendar is too large to expand")
            frequency = str(rule.get("FREQ", [""])[0]).upper()
            interval = int(rule.get("INTERVAL", [1])[0]) or 1
            if frequency not in periods or interval < 1:
                raise TooManyRepeats("calendar is too large to expand")
            begin = event.decoded("DTSTART")
            begin_date = begin.date() if isinstance(begin, datetime) else begin
            span_days = max(0, (window_end - begin_date).days)
            steps = span_days // (periods[frequency] * interval) + 1
            for field in ("BYDAY", "BYMONTHDAY", "BYMONTH", "BYYEARDAY", "BYWEEKNO", "BYHOUR"):
                steps *= max(1, len(rule.get(field, [])))
            if "COUNT" in rule:
                count = int(rule["COUNT"][0])
                if count < 1:
                    raise TooManyRepeats("calendar is too large to expand")
                steps = min(steps, count)
            total_steps += steps
        rdates = event.get("RDATE", [])
        if not isinstance(rdates, list):
            rdates = [rdates]
        total_steps += sum(len(value.dts) for value in rdates)
        if total_steps > MAX_RRULE_STEPS:
            raise TooManyRepeats("calendar is too large to expand")


def occurrence_ids(
    records: list[CommitmentRecord], stored: Mapping[str, datetime]
) -> list[CommitmentRecord]:
    """``uid|date`` for one occurrence a day, ``uid|date|HHMM`` for the others.

    ``stored`` maps the ids already saved to their start, so an id stays with its occurrence
    when another one on that day is added or dropped. New ones: the earliest takes the bare id.
    """
    days: dict[str, list[CommitmentRecord]] = {}
    for record in sorted(records, key=lambda record: record.start):
        days.setdefault(f"{record.uid}|{record.start.date().isoformat()}", []).append(record)
    result = []
    for bare, group in days.items():
        timed = [f"{bare}|{record.start:%H%M}" for record in group]
        free = [i for i, name in enumerate(timed) if name not in stored]
        if free:
            keeper = free[0]
            if bare in stored:  # nearest, not equal: an applied plan may have moved it
                keeper = min(free, key=lambda i: abs(group[i].start - stored[bare]))
            timed[keeper] = bare
        result.extend(replace(record, id=name) for record, name in zip(group, timed, strict=True))
    return sorted(result, key=lambda record: (record.start, record.id))


def expand_calendar(
    ics_bytes: bytes,
    owner_id: str,
    start: date,
    days: int = 7,
    *,
    default_tz: ZoneInfo | None = None,
    skip_all_day: bool = False,
    all_day: list | None = None,
) -> list[CommitmentRecord]:
    if days <= 0:
        raise ValueError("days must be positive")
    calendar = Calendar.from_ical(ics_bytes)
    end_date = start + timedelta(days=days)
    _check_expansion_bounds(calendar, end_date)
    events = recurring_ical_events.of(calendar).between(start, end_date)
    records = []
    for event in events:
        if str(event.get("STATUS", "")).upper() == "CANCELLED":
            continue
        begin = event.decoded("DTSTART")
        end = event.end
        if isinstance(begin, datetime) and end == begin and not event.get("DURATION"):
            end = begin + timedelta(minutes=DEFAULT_EVENT_MINUTES)
        if not isinstance(begin, datetime) or not isinstance(end, datetime):
            if skip_all_day and not isinstance(begin, datetime) and not isinstance(end, datetime):
                if all_day is not None:
                    all_day.append(str(event["UID"]))
                continue
            raise TypeError("calendar events must have datetime start and end")
        if default_tz is not None:
            if begin.tzinfo is None or begin.utcoffset() is None:
                begin = begin.replace(tzinfo=default_tz)
            if end.tzinfo is None or end.utcoffset() is None:
                end = end.replace(tzinfo=default_tz)
        if (
            begin.tzinfo is None
            or begin.utcoffset() is None
            or end.tzinfo is None
            or end.utcoffset() is None
        ):
            raise ValueError("calendar events must be timezone-aware")
        if end <= begin:
            raise ValueError("calendar event end must follow start")
        if not start <= begin.date() < end_date:
            continue
        uid = str(event["UID"])
        categories = event.get("CATEGORIES")
        kind = str(categories.cats[0]).lower() if categories and categories.cats else "event"
        records.append(
            CommitmentRecord(
                id=f"{uid}|{begin.date().isoformat()}|{begin:%H%M}",
                uid=uid,
                title=str(event.get("SUMMARY", "Untitled event")),
                start=begin,
                end=end,
                location_name=str(event.get("LOCATION", "")),
                owner_id=owner_id,
                kind=kind,
            )
        )
    if len({record.id for record in records}) != len(records):
        raise ValueError("calendar contains duplicate occurrence ids")
    return occurrence_ids(records, {})


DEFAULT_ZONE = "America/Los_Angeles"  # only for a store that has no Household node (the seed)


async def _household_zone(household) -> str:
    rows = await household.read("MATCH (h:Household {id: 'household'}) RETURN h.timezone AS tz")
    return (rows[0]["tz"] if rows else None) or DEFAULT_ZONE


async def export_calendar(
    household,
    person_id: str,
    *,
    viewer_id: str | None = None,
    keys=None,
    feed_name: str | None = None,
    tz: str | ZoneInfo | None = None,
) -> bytes:
    """RFC 5545 calendar of the commitments the person owns in the household store."""
    rows = await household.read(
        "MATCH (c:Commitment {owner_id: $id}) OPTIONAL MATCH (c)-[:AT]->(l:Location) "
        "RETURN c.id AS id, c.uid AS uid, c.title AS title, c.start AS start, c.end AS end, "
        "c.version AS version, c.visibility AS visibility, c.title_sealed AS title_sealed, "
        "l.name AS location ORDER BY c.start, c.id",
        {"id": person_id},
    )
    zone = tz if isinstance(tz, ZoneInfo) else ZoneInfo(tz or await _household_zone(household))
    calendar = Calendar()
    calendar.add("PRODID", "-//wegotchu//Household calendar export//EN")
    calendar.add("VERSION", "2.0")
    if feed_name is not None:
        calendar.add("X-WR-CALNAME", f"wegotchu - {feed_name}")
        calendar.add("REFRESH-INTERVAL", timedelta(hours=1), parameters={"VALUE": "DURATION"})
        calendar.add("X-PUBLISHED-TTL", vDuration(timedelta(hours=1)))
    calendar.add_component(Timezone.from_tzid(zone.key))
    uid_counts: dict[str, int] = {}
    for row in rows:
        uid = row["uid"] or str(row["id"]).split("|")[0]
        uid_counts[uid] = uid_counts.get(uid, 0) + 1
    stamp = datetime.now(UTC)
    for row in rows:
        uid = row["uid"] or str(row["id"]).split("|")[0]
        start = _as_datetime(row["start"]).astimezone(zone)
        end = _as_datetime(row["end"]).astimezone(zone)
        event = Event()
        # Occurrences share a uid, so each one gets its date (and time) as a suffix.
        suffix = str(row["id"]).removeprefix(f"{uid}|").replace("|", "-")
        event.add("UID", uid if uid_counts[uid] == 1 else f"{uid}-{suffix}")
        event.add("DTSTAMP", stamp)
        event.add("DTSTART", start)
        event.add("DTEND", end)
        event.add("SUMMARY", reveal(keys, person_id, row, viewer_id))
        private_for_viewer = row.get("visibility") == "busy_only" and viewer_id != person_id
        if row["location"] and not private_for_viewer:
            event.add("LOCATION", row["location"])
        event.add("SEQUENCE", int(row["version"] or 1))
        calendar.add_component(event)
    return calendar.to_ical()


def _as_datetime(value) -> datetime:
    return value if isinstance(value, datetime) else datetime.fromisoformat(str(value))
