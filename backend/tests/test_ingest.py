"""Seed and calendar ingestion contracts."""

import shutil
from datetime import date, time
from pathlib import Path

import pytest
import yaml
from backend.app.ingest.ics import expand_calendar
from backend.app.ingest.seed import load_seed

SEED = Path(__file__).resolve().parents[2] / "seed"


def test_calendar_expands_weekdays_and_meeting():
    school = expand_calendar((SEED / "sophie.ics").read_bytes(), "sophie", date(2026, 12, 14))
    school = [item for item in school if item.uid == "sophie-school@wegotchu"]
    assert [item.start.date() for item in school] == [date(2026, 12, day) for day in range(14, 19)]
    assert all(item.start.time() == time(9) and item.end.time() == time(17, 30) for item in school)
    assert all(str(item.start.tzinfo) == "America/Los_Angeles" for item in school)
    sarah = expand_calendar((SEED / "sarah.ics").read_bytes(), "sarah", date(2026, 12, 14))
    meeting = next(item for item in sarah if item.uid == "sarah-meeting@wegotchu")
    assert meeting.id == "sarah-meeting@wegotchu|2026-12-15"
    assert meeting.start.time() == time(15) and meeting.end.time() == time(17)
    assert meeting.start.utcoffset().total_seconds() == -28800


def medicine(*extra):
    lines = [
        "BEGIN:VCALENDAR",
        "VERSION:2.0",
        "BEGIN:VEVENT",
        "UID:med@test",
        "DTSTART:20261215T090000Z",
        "DTEND:20261215T093000Z",
        "RRULE:FREQ=DAILY;BYHOUR=9,15;COUNT=2",
        "END:VEVENT",
        *extra,
        "END:VCALENDAR",
    ]
    return "\r\n".join(lines).encode()


def test_several_occurrences_on_one_day_get_distinct_ids():
    records = expand_calendar(medicine(), "sarah", date(2026, 12, 14))
    assert [(item.id, item.start.hour) for item in records] == [
        ("med@test|2026-12-15", 9),
        ("med@test|2026-12-15|1500", 15),
    ]


def test_two_occurrences_at_the_same_time_are_still_refused():
    moved_onto_the_first = (
        "BEGIN:VEVENT",
        "UID:med@test",
        "RECURRENCE-ID:20261215T150000Z",
        "DTSTART:20261215T090000Z",
        "DTEND:20261215T094500Z",
        "END:VEVENT",
    )
    with pytest.raises(ValueError, match="duplicate occurrence ids"):
        expand_calendar(medicine(*moved_onto_the_first), "sarah", date(2026, 12, 14))


@pytest.mark.parametrize("mutation, expected", [("unknown", "unexpected"), ("location", "travel")])
def test_load_seed_rejects_unknown_fields_and_references(tmp_path, mutation, expected):
    target = tmp_path / "seed"
    shutil.copytree(SEED, target)
    path = target / "household.yaml"
    data = yaml.safe_load(path.read_text(encoding="utf-8"))
    if mutation == "unknown":
        data["unexpected"] = True
    else:
        data["travel"][0]["to"] = "not-a-location"
    path.write_text(yaml.safe_dump(data), encoding="utf-8")
    with pytest.raises(ValueError, match=expected) as error:
        load_seed(target)
    assert "household.yaml" in str(error.value)
