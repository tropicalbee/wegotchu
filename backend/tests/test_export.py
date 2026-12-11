import asyncio

from backend.app.ingest.ics import export_calendar
from backend.app.planning.apply import affected_people, apply_plan, record_approval
from icalendar import Calendar


def ride_event(data):
    calendar = Calendar.from_ical(data)
    events = [e for e in calendar.walk("VEVENT") if str(e["UID"]).startswith("ellie-ride")]
    assert len(events) == 1
    return events[0]


def test_export_before_and_after_apply(seed_demo):
    async def scenario():
        async with seed_demo() as demo:
            before = await export_calendar(demo.household, "william")
            event = ride_event(before)
            assert event["DTSTART"].dt.strftime("%Y%m%dT%H%M%S") == "20261215T164500"
            assert event["SEQUENCE"] == 1
            for person in await affected_people(demo.household, demo.plan_id):
                await record_approval(demo.household, demo.plan_id, person, "approve")
            await apply_plan(demo.household, demo.plan_id)
            after = await export_calendar(demo.household, "william")
            assert b"DTSTART;TZID=America/Los_Angeles:20261215T163000" in after
            assert b"BEGIN:VTIMEZONE" in after and b"RRULE" not in after
            event = ride_event(after)
            assert event["DTSTART"].dt.strftime("%H%M") == "1630"
            assert event["DTEND"].dt.strftime("%H%M") == "1715"
            assert event["SEQUENCE"] == 2
            assert event["LOCATION"] == "Clinic"
            uids = [str(e["UID"]) for e in Calendar.from_ical(after).walk("VEVENT")]
            assert len(uids) == len(set(uids))
            assert any(u.startswith("sophie-pickup") for u in uids)

    asyncio.run(scenario())


def test_export_uses_the_household_own_zone(seed_demo):
    async def scenario():
        async with seed_demo() as demo:
            await demo.household.write(
                "CREATE (:Household {id: 'household', name: 'Mehta', timezone: 'Asia/Kolkata'})"
            )
            # An Indian family keeps its own clock times: its calendars hold the ride at 16:45 IST.
            await demo.household.write(
                "MATCH (c:Commitment) WHERE c.uid STARTS WITH 'ellie-ride' "
                "SET c.start = datetime('2026-12-15T16:45:00+05:30'), c.end = datetime('2026-12-15T17:30:00+05:30')"
            )
            data = await export_calendar(demo.household, "william")
            assert b"TZID=Asia/Kolkata" in data and b"America/Los_Angeles" not in data
            event = ride_event(data)
            assert b"DTSTART;TZID=Asia/Kolkata:20261215T164500" in data
            assert event["DTSTART"].dt.tzinfo.key == "Asia/Kolkata"

    asyncio.run(scenario())
