"""A calendar stays true: plans survive syncs, shared invitations, weekly duties, long nights."""

import asyncio
from datetime import UTC, datetime, time, timedelta
from pathlib import Path
from types import SimpleNamespace
from urllib.parse import quote
from zoneinfo import ZoneInfo

import pytest
from backend.app.ingest.sources import calendar_sync_loop
from backend.app.planning.apply import _change_statements
from backend.tests.test_api import running, use_member
from backend.tests.test_e2e import run_to_done
from icalendar import Calendar, Event

SEED = Path(__file__).resolve().parents[2] / "seed"

SNAPSHOT = (
    "MATCH (c:Commitment) OPTIONAL MATCH (c)-[r:REQUIRES]->(p:Person) "
    "RETURN c.id AS id, c.owner_id AS owner, toString(c.start) AS start, toString(c.end) AS end, "
    "c.version AS version, p.id AS required ORDER BY id, required"
)


def ics(zone, *entries, rule=None):
    """entries: (uid, title, day, "HH:MM", "HH:MM")."""
    calendar = Calendar()
    calendar.add("VERSION", "2.0")
    calendar.add("PRODID", "-//test//EN")
    for uid, title, day, begin, end in entries:
        event = Event()
        event.add("UID", uid)
        event.add("SUMMARY", title)
        event.add("DTSTART", datetime.combine(day, time.fromisoformat(begin), zone))
        event.add("DTEND", datetime.combine(day, time.fromisoformat(end), zone))
        if rule:
            event.add("RRULE", rule)
        calendar.add_component(event)
    return calendar.to_ical()


async def one(state, commitment_id):
    rows = await state.household.read(
        "MATCH (c:Commitment {id: $id}) RETURN c.owner_id AS owner, c.start AS start, "
        "c.title AS title, c.version AS version",
        {"id": commitment_id},
    )
    return rows[0] if rows else None


async def links(state, commitment_id):
    return await state.household.read(
        "MATCH (c:Commitment {id: $id})-[r:FOR|REQUIRES|DEPENDS_ON]->(t) "
        "RETURN type(r) AS kind, t.id AS to ORDER BY kind, to",
        {"id": commitment_id},
    )


async def change(state, **item):
    await state.household.transaction(
        _change_statements(item, {}, plan_id="p1", now=datetime.now(UTC))
    )


def hour(row):
    value = row["start"]
    value = value if isinstance(value, datetime) else datetime.fromisoformat(str(value))
    return value.astimezone(ZoneInfo("America/Los_Angeles")).hour


def test_an_applied_plan_survives_every_calendar_sync(tmp_path):
    async def scenario():
        async with running(tmp_path) as (app, client):
            state = app.state.wegotchu
            run_id, _ = await run_to_done(client)
            plan = (await client.get(f"/runs/{run_id}")).json()["plans"][0]
            for who in plan["affected_people"]:
                person = who if isinstance(who, str) else who["id"]
                await use_member(app, client, person)
                response = await client.post(
                    f"/plans/{plan['plan_id']}/approve",
                    json={"person_id": person, "decision": "approve"},
                )
                assert response.status_code == 200, response.text
            response = await client.post(f"/plans/{plan['plan_id']}/apply", json={})
            assert response.status_code == 200, response.text
            applied = await state.household.read(SNAPSHOT)
            for _ in range(2):
                for person in ("ellie", "sarah", "william", "sophie", "emma"):
                    await state.sources.ingest(
                        person,
                        (SEED / f"{person}.ics").read_bytes(),
                        replace=True,
                        keep_copy=False,
                    )
                # Next Monday is new to the window; everything already there is untouched.
                ids = {row["id"] for row in applied}
                rows = await state.household.read(SNAPSHOT)
                assert [row for row in rows if row["id"] in ids] == applied

    asyncio.run(scenario())


def test_taken_over_and_dropped_events_follow_their_own_calendar(tmp_path):
    async def scenario():
        async with running(tmp_path) as (app, _client):
            state = app.state.wegotchu
            zone = state.onboarding.household_zone()
            day = state.onboarding.household_day()
            pick, gym = f"pick@t|{day}", f"gym@t|{day}"

            async def sync(person, *entries):
                return await state.sources.ingest(
                    person, ics(zone, *entries), replace=True, keep_copy=False
                )

            duty = ("pick@t", "Pickup", day, "17:00", "17:30")
            class_ = ("gym@t", "Gym", day, "19:00", "20:00")
            await sync("sarah", duty, class_)
            await change(state, kind="reassign", commitment_id=pick, to_person_id="william")
            await change(state, kind="drop", commitment_id=gym)

            await sync("william")  # his calendar never had the pickup
            assert (await one(state, pick))["owner"] == "william"
            again = await sync("sarah", duty, class_)
            assert (again["imported"], again["updated"], again["removed"]) == (0, 0, 0)
            assert await one(state, gym) is None
            assert (await one(state, pick))["owner"] == "william"

            # The outside times change: they win, and the person who took it over keeps it.
            before = (await one(state, pick))["version"]
            await sync(
                "sarah",
                ("pick@t", "Pickup", day, "18:00", "18:30"),
                ("gym@t", "Gym", day, "20:00", "21:00"),
            )
            moved = await one(state, pick)
            assert (moved["owner"], hour(moved), moved["version"]) == ("william", 18, before + 1)
            assert hour(await one(state, gym)) == 20

            # Gone from Sarah's calendar: her sync removes it, although William holds it.
            assert (await sync("sarah"))["removed"] == 2
            assert await one(state, pick) is None

    asyncio.run(scenario())


def test_shared_invitation_gives_each_person_a_copy(tmp_path):
    async def scenario():
        async with running(tmp_path) as (app, _client):
            state = app.state.wegotchu
            zone = state.onboarding.household_zone()
            day = state.onboarding.household_day()

            async def sync(person, title, begin):
                return await state.sources.ingest(
                    person,
                    ics(zone, ("party@g", title, day, begin, "21:00")),
                    replace=True,
                    keep_copy=False,
                )

            await sync("sarah", "Party", "19:00")
            assert (await sync("william", "Party", "19:00"))["imported"] == 1
            again = await sync("william", "Party", "19:00")
            assert (again["imported"], again["updated"], again["removed"]) == (0, 0, 0)
            # Nobody writes to the other person's event.
            await sync("william", "Changed by William", "20:00")
            hers = await one(state, f"party@g|{day}")
            assert (hers["owner"], hers["title"], hour(hers), hers["version"]) == (
                "sarah",
                "Party",
                19,
                1,
            )
            his = await one(state, f"party@g#william|{day}")
            assert (his["owner"], his["title"]) == ("william", "Changed by William")

    asyncio.run(scenario())


def test_a_weekly_series_carries_its_people_to_the_next_week(tmp_path):
    async def scenario():
        async with running(tmp_path) as (app, _client):
            state = app.state.wegotchu
            zone = state.onboarding.household_zone()
            day = state.onboarding.household_day()
            later = day + timedelta(days=7)
            weekly = {"freq": "weekly"}

            async def sync(person, uid):
                return await state.sources.ingest(
                    person,
                    ics(zone, (uid, "Duty", day, "17:00", "17:30"), rule=weekly),
                    replace=True,
                    keep_copy=False,
                )

            await sync("sarah", "pick@w")
            await sync("sophie", "school@w")
            first = f"pick@w|{day}"
            await state.household.transaction(
                [
                    (
                        (
                            "MATCH (c:Commitment {id: $id}), (s:Person {id: 'sophie'}), "
                            "(p:Person {id: 'sarah'}), (t:Commitment {id: $school}) "
                            "CREATE (c)-[:FOR]->(s), (c)-[:REQUIRES {capability: 'driver'}]->(p), "
                            "(c)-[:DEPENDS_ON]->(t)"
                        ),
                        {"id": first, "school": f"school@w|{day}"},
                    )
                ]
            )
            # William covers this week only.
            await change(state, kind="reassign", commitment_id=first, to_person_id="william")
            await state.household.transaction(
                [
                    (
                        (
                            "MATCH (c:Commitment {id: $id}), (p:Person {id: 'william'}) "
                            "CREATE (c)-[:REQUIRES {capability: 'driver'}]->(p)"
                        ),
                        {"id": first},
                    )
                ]
            )
            state.onboarding.household_day = lambda: later
            await sync("sarah", "pick@w")
            next_pick = f"pick@w|{later}"
            assert (await one(state, next_pick))["owner"] == "sarah"
            expected = [{"kind": "FOR", "to": "sophie"}, {"kind": "REQUIRES", "to": "sarah"}]
            assert await links(state, next_pick) == expected
            # The other series syncs afterwards and the wait is picked up then.
            await sync("sophie", "school@w")
            assert await links(state, next_pick) == [
                {"kind": "DEPENDS_ON", "to": f"school@w|{later}"},
                *expected,
            ]
            # The same invitation in another calendar inherits none of Sarah's edges.
            await sync("emma", "pick@w")
            assert await links(state, f"pick@w#emma|{later}") == []

    asyncio.run(scenario())


def test_manual_repeats_roll_into_new_days_once(tmp_path):
    async def scenario():
        async with running(tmp_path) as (app, client):
            state = app.state.wegotchu
            day = state.onboarding.household_day()
            spec = {
                "title": "Flute",
                "start": f"{day}T09:00:00",
                "end": f"{day}T10:00:00",
                "repeat": "weekly",
                "place_id": "school",
                "for_person_id": "sophie",
                "visibility": "busy_only",
            }
            await use_member(app, client, "sarah")
            created = (await client.post("/me/commitments", json=spec)).json()["commitments"]
            uid = created[0]["id"].split("|")[0]
            later = day + timedelta(days=7)
            state.onboarding.household_day = lambda: later
            await state.sources.roll_forward()
            await state.sources.roll_forward()
            rows = await state.household.read(
                "MATCH (c:Commitment {uid: $uid}) OPTIONAL MATCH (c)-[:AT]->(l:Location) "
                "RETURN c.id AS id, c.title AS title, c.visibility AS v, l.id AS place ORDER BY id",
                {"uid": uid},
            )
            assert rows == [
                {"id": f"{uid}|{d}", "title": "Busy", "v": "busy_only", "place": "school"}
                for d in (day, later)
            ]
            assert await links(state, f"{uid}|{later}") == [
                {"kind": "FOR", "to": "sophie"},
                {"kind": "REQUIRES", "to": "sarah"},
            ]
            # A removed day stays removed; the week after still comes.
            assert (await client.delete(f"/me/commitments/{uid}|{later}")).status_code < 300
            await state.sources.roll_forward()
            assert await one(state, f"{uid}|{later}") is None
            after = later + timedelta(days=7)
            state.onboarding.household_day = lambda: after
            await state.sources.roll_forward()
            assert await one(state, f"{uid}|{after}")

    asyncio.run(scenario())


def test_an_uploaded_file_is_read_again_as_days_pass(tmp_path):
    async def scenario():
        async with running(tmp_path, imports_dir=tmp_path / "imports") as (app, _client):
            state = app.state.wegotchu
            zone = state.onboarding.household_zone()
            day = state.onboarding.household_day()
            later = day + timedelta(days=7)
            data = ics(zone, ("swim@f", "Swim", day, "07:00", "08:00"), rule={"freq": "weekly"})
            await state.sources.ingest("sarah", data, replace=False, keep_copy=True)
            # A file named for a longer id is not Sarah's.
            other = ics(zone, ("other@f", "Not hers", later, "07:00", "08:00"))
            (tmp_path / "imports" / "sarah-x-29990101T000000000000.ics").write_bytes(other)
            state.onboarding.household_day = lambda: later
            await state.sources.roll_forward()
            assert await one(state, f"swim@f|{later}")
            assert await one(state, f"swim@f|{day}")
            assert await one(state, f"other@f|{later}") is None

    asyncio.run(scenario())


def test_night_shift_and_left_out_all_day_events(tmp_path):
    async def scenario():
        async with running(tmp_path) as (app, client):
            state = app.state.wegotchu
            day = state.onboarding.household_day()
            next_day = day + timedelta(days=1)
            await use_member(app, client, "sarah")
            spec = {"title": "Night shift", "start": f"{day}T23:00:00", "repeat": "weekdays"}
            response = await client.post(
                "/me/commitments", json={**spec, "end": f"{next_day}T01:00:00"}
            )
            assert response.status_code == 201, response.text
            spans = {
                datetime.fromisoformat(row["end"]) - datetime.fromisoformat(row["start"])
                for row in response.json()["commitments"]
            }
            assert spans == {timedelta(hours=2)}
            for end in (f"{next_day}T23:01:00", f"{day}T22:00:00"):
                response = await client.post("/me/commitments", json={**spec, "end": end})
                assert response.status_code == 422
                assert response.json()["detail"] == (
                    "The end has to be after the start, within a day."
                )
            holiday = Calendar()
            holiday.add("VERSION", "2.0")
            event = Event()
            event.add("UID", "holiday@t")
            event.add("DTSTART", day)
            event.add("DTEND", next_day)
            holiday.add_component(event)
            result = await state.sources.ingest(
                "sarah", holiday.to_ical(), replace=False, keep_copy=False
            )
            assert (result["all_day"], result["imported"]) == (1, 0)

    asyncio.run(scenario())


def test_the_hourly_loop_fills_the_window_at_start_and_each_pass():
    calls = []

    async def roll():
        calls.append("roll")

    async def sync():
        calls.append("sync")

    async def sleep(_seconds):
        if "sync" in calls:
            raise asyncio.CancelledError

    with pytest.raises(asyncio.CancelledError):
        asyncio.run(
            calendar_sync_loop(SimpleNamespace(roll_forward=roll, sync_all=sync), sleep=sleep)
        )
    assert calls == ["roll", "roll", "sync"]


def test_a_taken_over_private_event_shows_busy_to_the_new_holder(tmp_path):
    async def scenario():
        async with running(tmp_path) as (app, client):
            state = app.state.wegotchu
            day = state.onboarding.household_day()
            pickup = f"sophie-pickup@wegotchu|{day}"
            await use_member(app, client, "sarah")
            response = await client.patch(
                f"/me/commitments/{quote(pickup, safe='')}", json={"visibility": "busy_only"}
            )
            assert response.status_code == 200, response.text
            title = await state.sources.list_own("sarah")
            secret = next(row["title"] for row in title if row["id"] == pickup)
            assert secret != "Busy"
            run_id, _ = await run_to_done(client)
            plan = (await client.get(f"/runs/{run_id}")).json()["plans"][0]
            for who in plan["affected_people"]:
                person = who if isinstance(who, str) else who["id"]
                await use_member(app, client, person)
                await client.post(
                    f"/plans/{plan['plan_id']}/approve",
                    json={"person_id": person, "decision": "approve"},
                )
            response = await client.post(f"/plans/{plan['plan_id']}/apply", json={})
            assert response.status_code == 200, response.text
            holder = (await one(state, pickup))["owner"]
            assert holder != "sarah"
            await use_member(app, client, holder)
            for path in ("/household/graph", "/thread", f"/export/{holder}.ics"):
                response = await client.get(path)
                assert response.status_code == 200, (path, response.text)
                assert secret not in response.text, path

    asyncio.run(scenario())


def test_an_upload_older_than_a_removed_link_is_not_read_again(tmp_path):
    async def scenario():
        async with running(tmp_path, imports_dir=tmp_path / "imports") as (app, _client):
            state = app.state.wegotchu
            zone = state.onboarding.household_zone()
            day = state.onboarding.household_day()
            later = day + timedelta(days=7)
            weekly = {"freq": "weekly"}
            old = ics(zone, ("old@f", "Old", day, "07:00", "08:00"), rule=weekly)
            await state.sources.ingest("sarah", old, replace=False, keep_copy=True)
            await state.auth.save_calendar_link("sarah", "sealed", "calendar.example")
            await state.auth.remove_calendar_link("sarah")
            state.onboarding.household_day = lambda: later
            await state.sources.roll_forward()
            assert await one(state, f"old@f|{later}") is None
            # A file saved after the link was removed counts again.
            new = ics(zone, ("new@f", "New", day, "09:00", "10:00"), rule=weekly)
            await state.sources.ingest("sarah", new, replace=False, keep_copy=True)
            state.onboarding.household_day = lambda: later + timedelta(days=7)
            await state.sources.roll_forward()
            assert await one(state, f"new@f|{later + timedelta(days=7)}")

    asyncio.run(scenario())


def test_a_rename_in_the_calendar_keeps_the_time_a_plan_chose(tmp_path):
    async def scenario():
        async with running(tmp_path) as (app, _client):
            state = app.state.wegotchu
            zone = state.onboarding.household_zone()
            day = state.onboarding.household_day()
            visit = f"visit@t|{day}"

            async def sync(title):
                await state.sources.ingest(
                    "ellie",
                    ics(zone, ("visit@t", title, day, "17:00", "18:00")),
                    replace=True,
                    keep_copy=False,
                )

            await sync("Appointment")
            await change(
                state,
                kind="move",
                commitment_id=visit,
                new_start=datetime.combine(day, time(16, 30), zone).isoformat(),
                new_end=datetime.combine(day, time(17, 30), zone).isoformat(),
            )
            await sync("Check-up")
            row = await one(state, visit)
            assert (row["title"], hour(row), str(row["start"])[14:16]) == ("Check-up", 16, "30")

    asyncio.run(scenario())


def test_an_invitation_replaces_the_event_kept_from_a_removed_member(tmp_path):
    async def scenario():
        async with running(tmp_path) as (app, _client):
            state = app.state.wegotchu
            zone = state.onboarding.household_zone()
            day = state.onboarding.household_day()
            data = ics(zone, ("party@g", "Party", day, "19:00", "21:00"))

            async def sync(person):
                return await state.sources.ingest(person, data, replace=True, keep_copy=False)

            await sync("sarah")
            # What removing Sarah leaves behind when William holds her event.
            await change(
                state, kind="reassign", commitment_id=f"party@g|{day}", to_person_id="william"
            )
            await state.household.write(
                "MATCH (c:Commitment {id: $id}) SET c.source = 'manual', c.calendar_owner = 'william'",
                {"id": f"party@g|{day}"},
            )
            assert (await sync("william"))["imported"] == 1
            again = await sync("william")
            assert (again["imported"], again["updated"], again["removed"]) == (0, 0, 0)
            assert await state.household.read(
                "MATCH (c:Commitment) WHERE c.uid STARTS WITH 'party@g' RETURN c.id AS id"
            ) == [{"id": f"party@g#william|{day}"}]

    asyncio.run(scenario())
