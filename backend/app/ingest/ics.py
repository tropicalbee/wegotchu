"""Expand calendar occurrences into stable, timezone-aware records."""

from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta
from zoneinfo import ZoneInfo

import recurring_ical_events
from icalendar import Calendar, Event, Timezone, vDuration

from ..graph.visibility import reveal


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


def expand_calendar(
    ics_bytes: bytes,
    owner_id: str,
    start: date,
    days: int = 7,
    *,
    default_tz: ZoneInfo | None = None,
    skip_all_day: bool = False,
) -> list[CommitmentRecord]:
    if days <= 0:
        raise ValueError("days must be positive")
    calendar = Calendar.from_ical(ics_bytes)
    end_date = start + timedelta(days=days)
    events = recurring_ical_events.of(calendar).between(start, end_date)
    records = []
    for event in events:
        begin = event.decoded("DTSTART")
        end = event.decoded("DTEND")
        if not isinstance(begin, datetime) or not isinstance(end, datetime):
            if skip_all_day and not isinstance(begin, datetime) and not isinstance(end, datetime):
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
                id=f"{uid}|{begin.date().isoformat()}",
                uid=uid,
                title=str(event["SUMMARY"]),
                start=begin,
                end=end,
                location_name=str(event.get("LOCATION", "")),
                owner_id=owner_id,
                kind=kind,
            )
        )
    if len({record.id for record in records}) != len(records):
        raise ValueError("calendar contains duplicate occurrence ids")
    return sorted(records, key=lambda record: (record.start, record.id))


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
        # Recurring series share a uid, so each occurrence gets its date as a suffix.
        event.add("UID", uid if uid_counts[uid] == 1 else f"{uid}-{str(row['id']).split('|')[-1]}")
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
