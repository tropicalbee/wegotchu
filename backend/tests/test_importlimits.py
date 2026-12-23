import asyncio
import threading
import time
from datetime import date, timedelta

import pytest
from backend.app.ingest.ics import expand_calendar
from backend.tests.test_api import running, use_member

DAY = date(2026, 12, 15)
HOSTILE = [
    "FREQ=SECONDLY;COUNT=10000000",
    "FREQ=MINUTELY",
    "FREQ=HOURLY",
    "FREQ=DAILY;BYMINUTE=0,1,2",
    "FREQ=DAILY;COUNT=100000",
]


def calendar(
    rule=None,
    *,
    uid="limits-test",
    summary="SUMMARY:Planning",
    ending="DTEND:20261215T100000Z",
    padding=0,
):
    return (
        "BEGIN:VCALENDAR\r\nVERSION:2.0\r\nBEGIN:VEVENT\r\nUID:"
        + uid
        + "\r\nDTSTART:20261215T090000Z\r\n"
        + ending
        + "\r\n"
        + summary
        + "\r\nLOCATION:Home\r\n"
        + ("RRULE:" + rule + "\r\n" if rule else "")
        + ("DESCRIPTION:" + "a" * padding + "\r\n" if padding else "")
        + "END:VEVENT\r\nEND:VCALENDAR\r\n"
    ).encode()


async def upload(client, data, person="sarah"):
    return await client.post(
        "/household/import-ics",
        data={"person_id": person},
        files={"file": ("calendar.ics", data, "text/calendar")},
    )


async def snapshot(app):
    state = app.state.wegotchu
    return (
        await state.household.read(
            "MATCH (c:Commitment) RETURN c.id AS id, c.version AS version ORDER BY id"
        ),
        sorted(path.name for path in state.settings.imports_dir.glob("*.ics")),
    )


@pytest.mark.parametrize("rule", HOSTILE)
def test_expansion_rejects_hostile_rules(rule):
    # Missing guard must fail promptly rather than hang pytest's main thread.
    outcomes = []

    def expand():
        try:
            expand_calendar(calendar(rule), "sarah", DAY)
        except ValueError:
            outcomes.append("rejected")

    worker = threading.Thread(target=expand, daemon=True)
    worker.start()
    worker.join(10)
    assert not worker.is_alive()
    assert outcomes == ["rejected"]


def test_expansion_event_count_bound():
    from backend.app.config import MAX_CALENDAR_EVENTS

    events = b"".join(
        calendar(uid=f"event-{i}")
        .split(b"BEGIN:VEVENT")[1]
        .split(b"END:VCALENDAR")[0]
        .join([b"BEGIN:VEVENT", b""])
        for i in range(MAX_CALENDAR_EVENTS + 1)
    )
    with pytest.raises(ValueError, match="calendar is too large to expand"):
        expand_calendar(
            b"BEGIN:VCALENDAR\r\nVERSION:2.0\r\n" + events + b"END:VCALENDAR\r\n", "sarah", DAY
        )


def test_ancient_daily_start_rejected_before_expansion():
    started = time.monotonic()
    with pytest.raises(ValueError, match="calendar is too large to expand"):
        expand_calendar(calendar("FREQ=DAILY").replace(b"20261215", b"00010101"), "sarah", DAY)
    assert time.monotonic() - started < 2


def test_many_ancient_daily_events_rejected_without_writes(tmp_path):
    events = b"".join(
        b"BEGIN:VEVENT"
        + calendar("FREQ=DAILY", uid=f"ancient-{i}")
        .replace(b"20261215", b"00010101")
        .split(b"BEGIN:VEVENT")[1]
        .split(b"END:VCALENDAR")[0]
        for i in range(20)
    )
    data = b"BEGIN:VCALENDAR\r\nVERSION:2.0\r\n" + events + b"END:VCALENDAR\r\n"

    async def scenario():
        async with running(tmp_path, imports_dir=tmp_path / "imports") as (app, client):
            before = await snapshot(app)
            started = time.monotonic()
            response = await upload(client, data)
            assert (
                response.status_code == 422
                and response.json()["detail"]
                == "That calendar has too many repeating events for us to read."
            )
            assert time.monotonic() - started < 5
            assert await snapshot(app) == before

    asyncio.run(scenario())


@pytest.mark.parametrize(
    "rule,original_date,count",
    [
        ("FREQ=YEARLY", "19900315", 0),
        ("FREQ=DAILY", "20150105", 7),
        ("FREQ=WEEKLY;BYDAY=MO,WE,FR", "20200106", 3),
    ],
)
def test_reasonable_old_recurrences_still_import(tmp_path, rule, original_date, count):
    async def scenario():
        async with running(tmp_path, imports_dir=tmp_path / "imports") as (_app, client):
            data = calendar(rule).replace(b"20261215", original_date.encode())
            response = await upload(client, data)
            assert response.status_code == 200, response.text
            assert response.json()["imported"] == count

    asyncio.run(scenario())


def test_hostile_api_is_fast_and_writes_nothing(tmp_path):

    async def scenario():
        async with running(tmp_path, imports_dir=tmp_path / "imports") as (app, client):
            before = await snapshot(app)
            for rule in HOSTILE:
                started = time.monotonic()
                response = await upload(client, calendar(rule))
                assert response.status_code == 422
                assert (
                    response.json()["detail"]
                    == "That calendar has too many repeating events for us to read."
                )
                assert time.monotonic() - started < 5
                assert await snapshot(app) == before

    asyncio.run(scenario())


@pytest.mark.parametrize(
    "rule,count", [("FREQ=DAILY;COUNT=5", 5), ("FREQ=WEEKLY", 1), ("FREQ=DAILY;BYHOUR=9", 7)]
)
def test_allowed_rules_import(tmp_path, rule, count):
    async def scenario():
        async with running(tmp_path, imports_dir=tmp_path / "imports") as (_app, client):
            response = await upload(client, calendar(rule))
            assert response.status_code == 200, response.text
            assert response.json()["imported"] == count

    asyncio.run(scenario())


def test_multiple_daily_hours_import_every_occurrence(tmp_path):
    from backend.app.ingest.ics import _check_expansion_bounds
    from icalendar import Calendar

    data = calendar("FREQ=DAILY;BYHOUR=9,15")
    _check_expansion_bounds(Calendar.from_ical(data), DAY + timedelta(days=7))

    async def scenario():
        async with running(tmp_path, imports_dir=tmp_path / "imports") as (_app, client):
            response = await upload(client, data)
            assert response.status_code == 200 and response.json()["imported"] == 14

    asyncio.run(scenario())


def test_expansion_does_not_hold_decision_lock(tmp_path, monkeypatch):
    from backend.app.ingest import sources

    original = sources.expand_calendar

    async def scenario():
        async with running(tmp_path, imports_dir=tmp_path / "imports") as (app, client):
            seen = []
            expanded = threading.Event()
            main_thread = threading.get_ident()

            def observe(*args, **kwargs):
                seen.append((app.state.plan_decision_lock.locked(), threading.get_ident()))
                expanded.set()
                return original(*args, **kwargs)

            monkeypatch.setattr(sources, "expand_calendar", observe)
            assert (await upload(client, calendar())).status_code == 200
            assert seen[0][0] is False and seen[0][1] != main_thread
            expanded.clear()
            await app.state.plan_decision_lock.acquire()
            request = asyncio.create_task(upload(client, calendar(uid="waiting")))
            try:
                assert await asyncio.to_thread(expanded.wait, 2)
                assert not request.done()
            finally:
                app.state.plan_decision_lock.release()
                response = await request
            assert response.status_code == 200

    asyncio.run(scenario())


def test_body_limits_before_ingest_including_streaming(tmp_path, monkeypatch):
    async def scenario():
        async with running(tmp_path, imports_dir=tmp_path / "imports") as (app, client):
            calls = []
            original = app.state.wegotchu.sources.ingest

            async def observe(*args, **kwargs):
                calls.append(True)
                return await original(*args, **kwargs)

            monkeypatch.setattr(app.state.wegotchu.sources, "ingest", observe)
            before = await snapshot(app)
            response = await upload(client, calendar(padding=2_000_000))
            assert (
                response.status_code == 413
                and response.json()["detail"] == "That calendar is too big. The limit is 1 MB."
            )
            assert not calls and await snapshot(app) == before
            boundary = "limit-boundary"
            body = (
                f'--{boundary}\r\nContent-Disposition: form-data; name="person_id"\r\n\r\nsarah\r\n--{boundary}\r\nContent-Disposition: form-data; name="file"; filename="cal.ics"\r\nContent-Type: text/calendar\r\n\r\n'.encode()
                + calendar(padding=2_000_000)
                + f"\r\n--{boundary}--\r\n".encode()
            )

            async def chunks():
                for i in range(0, len(body), 16384):
                    yield body[i : i + 16384]

            response = await client.post(
                "/household/import-ics",
                content=chunks(),
                headers={"Content-Type": f"multipart/form-data; boundary={boundary}"},
            )
            assert (
                response.status_code == 413
                and response.json()["detail"] == "That calendar is too big. The limit is 1 MB."
            )
            assert not calls and await snapshot(app) == before
            response = await client.put("/me/calendar-link", json={"url": "x" * 200_000})
            assert response.status_code == 413 and await snapshot(app) == before
            assert (
                await client.put("/me/calendar-link", json={"url": "http://invalid.test/cal.ics"})
            ).status_code == 422
            assert (await upload(client, calendar())).status_code == 200
            assert calls == [True]

    asyncio.run(scenario())


def test_upload_rate_is_per_person(tmp_path):
    async def scenario():
        async with running(tmp_path, imports_dir=tmp_path / "imports") as (app, client):
            for _ in range(20):
                assert (await upload(client, calendar())).status_code == 200
            before = await snapshot(app)
            response = await upload(client, calendar())
            assert response.status_code == 429 and "retry-after" in response.headers
            assert "Planning" not in response.text
            assert await snapshot(app) == before
            await use_member(app, client, "william")
            assert (
                await upload(client, calendar(uid="william-limits"), "william")
            ).status_code == 200

    asyncio.run(scenario())


def test_import_quota_before_disk_or_graph_write(tmp_path, monkeypatch):
    from backend.app.ingest import sources

    async def scenario():
        async with running(tmp_path, imports_dir=tmp_path / "imports") as (app, client):
            assert (await upload(client, calendar(padding=1300))).status_code == 200
            before = await snapshot(app)
            original_limit = sources.MAX_IMPORTS_DIR_BYTES
            monkeypatch.setattr(sources, "MAX_IMPORTS_DIR_BYTES", 2000)
            response = await upload(client, calendar(uid="quota-next", padding=1300))
            assert (
                response.status_code == 413
                and response.json()["detail"] == "import storage is full"
            )
            assert await snapshot(app) == before
            monkeypatch.setattr(sources, "MAX_IMPORTS_DIR_BYTES", original_limit)
            assert (
                await upload(client, calendar(uid="quota-next", padding=1300))
            ).status_code == 200

    asyncio.run(scenario())


def test_optional_fields_and_idempotent_upload(tmp_path):
    async def scenario():
        async with running(tmp_path, imports_dir=tmp_path / "imports") as (app, client):
            no_title = calendar(uid="no-title", summary="")
            no_end = calendar(uid="no-end", ending="")
            merged = no_title.replace(
                b"END:VCALENDAR\r\n", no_end.split(b"BEGIN:VEVENT")[1].join([b"BEGIN:VEVENT", b""])
            )
            response = await upload(client, merged)
            assert response.status_code == 200 and response.json()["imported"] == 2
            rows = await app.state.wegotchu.household.read(
                "MATCH (c:Commitment) WHERE c.uid IN ['no-title', 'no-end'] RETURN c.uid AS uid, c.title AS title, duration.between(c.start,c.end).minutes AS minutes, c.version AS version ORDER BY uid"
            )
            assert rows == [
                {"uid": "no-end", "title": "Planning", "minutes": 60, "version": 1},
                {"uid": "no-title", "title": "Untitled event", "minutes": 60, "version": 1},
            ]
            repeat = await upload(client, merged)
            assert (
                repeat.status_code == 200
                and repeat.json()["imported"] == repeat.json()["updated"] == 0
            )
            assert (
                await app.state.wegotchu.household.read(
                    "MATCH (c:Commitment) WHERE c.uid IN ['no-title', 'no-end'] RETURN c.uid AS uid, c.title AS title, duration.between(c.start,c.end).minutes AS minutes, c.version AS version ORDER BY uid"
                )
                == rows
            )
            changed = await upload(client, merged.replace(b"SUMMARY:Planning", b"SUMMARY:Updated"))
            assert changed.status_code == 200 and changed.json()["updated"] == 1
            versions = await app.state.wegotchu.household.read(
                "MATCH (c:Commitment) WHERE c.uid IN ['no-title', 'no-end'] RETURN c.uid AS uid, c.version AS version ORDER BY uid"
            )
            assert versions == [{"uid": "no-end", "version": 2}, {"uid": "no-title", "version": 1}]

    asyncio.run(scenario())


def test_duration_is_honoured():
    records = expand_calendar(calendar(ending="DURATION:PT30M"), "sarah", DAY)
    assert len(records) == 1
    assert (records[0].end - records[0].start).total_seconds() == 1800
