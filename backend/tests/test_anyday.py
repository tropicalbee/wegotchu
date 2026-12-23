"""Fixes and questions about any of the next seven days."""

import asyncio
from datetime import date, timedelta

import pytest
from backend.app import onboarding
from backend.app.agents.dayword import EventDay, event_day
from backend.app.thread import INTERRUPTED
from backend.tests.test_api import running, use_member

TUE = date(2026, 12, 15)
TOMORROW = "Sarah's weekly sync tomorrow is running till 18:30"
TOO_FAR = "I can only plan the next 7 days. Tell me again closer to the day."


def on(days):
    return EventDay(TUE + timedelta(days=days))


@pytest.mark.parametrize(
    "text, expected",
    [
        ("I'm late today", on(0)),
        ("stuck tonight", on(0)),
        ("Sophie is sick tomorrow", on(1)),
        ("Friday's pickup is cancelled", on(3)),
        ("Fri pickup is off", on(3)),
        ("pickup on tuesday", on(0)),
        ("Monday gym is cancelled", on(6)),
        ("gym next Tuesday", EventDay(too_far=True)),
        ("dentist on 18 Dec", on(3)),
        ("December 18th dentist is cancelled", on(3)),
        ("dentist on 30 Dec", EventDay(too_far=True)),
        ("dentist on 10 December", EventDay(too_far=True)),
        ("dentist on 31 February", EventDay()),
        ("my dentist moved to Friday", EventDay()),
        ("my dentist is postponed until tomorrow", EventDay()),
        ("dentist moved from Thursday to Friday", on(2)),
        ("tomorrow's dentist moved to Friday", on(1)),
        ("I sat in traffic, running late", EventDay()),
        ("swim on Sat is cancelled", on(4)),
        ("running late till 18:30", EventDay()),
    ],
)
def test_event_day(text, expected):
    assert event_day(text, TUE) == expected


@pytest.fixture
def monday(monkeypatch):
    """The household's today is the day before the example week's busy Tuesday."""
    monkeypatch.setattr(onboarding, "SEED_NOW", onboarding.SEED_NOW - timedelta(days=1))


async def finished_run(client, run_id):
    assert (await client.get(f"/runs/{run_id}/stream")).status_code == 200
    return (await client.get(f"/runs/{run_id}")).json()


async def fix(client, text):
    reply = (await client.post("/chat", json={"text": text, "find_fix": True})).json()
    assert reply["kind"] == "change", reply
    return reply["run_id"], await finished_run(client, reply["run_id"])


async def thread_run(client, run_id):
    items = (await client.get("/thread")).json()["items"]
    return next(item for item in items if item.get("run_id") == run_id)


def test_a_fix_for_tomorrow_is_named_approved_applied_and_counted(tmp_path, monday):
    async def scenario():
        async with running(tmp_path) as (app, client):
            household = app.state.wegotchu.household
            run_id, run = await fix(client, TOMORROW)
            plan = run["plans"][0]
            await use_member(app, client, "william")
            card = (await client.get(f"/plans/{plan['plan_id']}/card")).json()
            assert card["title"] == "You take Sophie school pickup, Tue 17:30"
            assert "Take Sophie school pickup, Tue 17:30" in card["mine"]
            inbox = (await client.get("/me/inbox")).json()["items"]
            assert inbox[0]["title"] == card["title"]
            assert "Tue" in (await thread_run(client, run_id))["summary"]
            why = (await client.get(f"/runs/{run_id}/why/emma")).json()
            assert why["path_text"].startswith("About Weekly sync, Tue 15:00: ")
            for person in plan["affected_people"]:
                await use_member(app, client, person)
                reply = await client.post(
                    f"/plans/{plan['plan_id']}/approve",
                    json={"person_id": person, "decision": "approve"},
                )
                assert reply.status_code == 200, reply.text
            applied = await client.post(f"/plans/{plan['plan_id']}/apply")
            assert applied.status_code == 200, applied.text
            covers = await household.read(
                "MATCH (:Person {id: 'william'})-[c:COVERED_FOR {run_id: $run}]->() "
                "RETURN c.date AS date",
                {"run": run_id},
            )
            assert [str(row["date"]) for row in covers] == ["2026-12-15"]
            assert await household.read("MATCH (p:PendingRun) RETURN p.id AS id") == []

    asyncio.run(scenario())


def test_without_a_day_word_the_nearest_matching_day_is_found(tmp_path, monday):
    async def scenario():
        async with running(tmp_path) as (app, client):
            run_id, _run = await fix(client, "Sarah's pickup is cancelled")
            rows = await app.state.wegotchu.household.read(
                "MATCH (:Run {id: $id})-[:TRIGGERED_BY]->(:Disruption)-[:AFFECTS]->(c) "
                "RETURN c.title AS title, c.start AS start",
                {"id": run_id},
            )
            assert rows[0]["title"] == "Sophie school pickup"
            assert str(rows[0]["start"]).startswith("2026-12-15")

    asyncio.run(scenario())


def test_a_day_too_far_ahead_is_answered_and_starts_nothing(tmp_path):
    async def scenario():
        async with running(tmp_path) as (app, client):
            text = "Sarah's pickup on 30 Dec is cancelled"
            chat = (await client.post("/chat", json={"text": text, "find_fix": True})).json()
            assert (chat["kind"], chat["text"]) == ("answer", TOO_FAR)
            run = await client.post("/runs", json={"text": text})
            assert (run.status_code, run.json()["detail"]) == (422, TOO_FAR)
            assert await app.state.wegotchu.household.read("MATCH (r:Run) RETURN r.id AS id") == []

    asyncio.run(scenario())


def test_questions_about_another_day(tmp_path, monday):
    async def scenario():
        async with running(tmp_path) as (_app, client):
            mine = await client.post("/chat", json={"text": "What's my day on Tuesday?"})
            assert "Weekly sync, Tue 15:00" in mine.json()["text"]
            who = await client.post("/chat", json={"text": "Who has pickup tomorrow?"})
            assert who.json()["text"] == "Sarah is doing Sophie school pickup, Tue 17:30."

    asyncio.run(scenario())


def test_choices_say_the_day_and_hide_busy_titles(tmp_path, monday):
    async def scenario():
        async with running(tmp_path) as (app, client):
            await use_member(app, client, "william")
            drive = (
                await app.state.wegotchu.household.read(
                    "MATCH (c:Commitment {title: 'Drive Ellie to appointment'}) RETURN c.id AS id"
                )
            )[0]["id"]
            hidden = await client.patch(
                f"/me/commitments/{drive}", json={"visibility": "busy_only"}
            )
            assert hidden.status_code == 200, hidden.text
            await use_member(app, client, "sarah")
            reply = (
                await client.post("/chat", json={"text": "tomorrow 18:30", "find_fix": True})
            ).json()
            assert reply["kind"] == "answer", reply
            assert {c["when"] for c in reply["choices"]} >= {"Tue 17:30"}
            assert "Sophie school pickup, Tue 17:30" in reply["text"]
            assert "Drive Ellie" not in str(reply)
            # A picked plan on another day is accepted.
            picked = next(c for c in reply["choices"] if c["title"] == "Weekly sync")
            fixed = await client.post(
                "/chat", json={"text": "running till 18:30", "about": picked["id"]}
            )
            assert fixed.json()["kind"] == "change", fixed.text
            run = await finished_run(client, fixed.json()["run_id"])
            assert run["plans"]

    asyncio.run(scenario())


def test_todays_choices_have_no_day(tmp_path):
    async def scenario():
        async with running(tmp_path) as (_app, client):
            reply = (await client.post("/chat", json={"text": "18:30"})).json()
            assert [c["when"] for c in reply["choices"]] == [None, None]

    asyncio.run(scenario())


def test_a_message_survives_a_restart(tmp_path, monkeypatch, monday):
    from backend.app.api import routes

    async def dies(state, record, *args, **kwargs):
        record.finished = True  # the server stopped before the run was written

    async def scenario():
        with monkeypatch.context() as patch:
            patch.setattr(routes, "_execute", dies)
            async with running(tmp_path) as (_app, client):
                run_id = (await client.post("/runs", json={"text": TOMORROW[:-1]})).json()["run_id"]
        for _ in range(2):  # a second restart adds nothing
            async with running(tmp_path) as (app, client):
                item = await thread_run(client, run_id)
                assert (item["text"], item["status"]) == (TOMORROW[:-1], "interrupted")
                assert item["summary"] == INTERRUPTED
                household = app.state.wegotchu.household
                assert await household.read("MATCH (p:PendingRun) RETURN p.id AS id") == []

    asyncio.run(scenario())


def test_a_failed_run_leaves_nothing_pending(tmp_path, monkeypatch, monday):
    from backend.app.api import routes

    async def boom(*args, **kwargs):
        raise RuntimeError("no")

    monkeypatch.setattr(routes, "run_graph", boom)

    async def scenario():
        async with running(tmp_path) as (app, client):
            run_id = (await client.post("/runs", json={"text": TOMORROW})).json()["run_id"]
            await client.get(f"/runs/{run_id}/stream")
            household = app.state.wegotchu.household
            assert await household.read("MATCH (p:PendingRun) RETURN p.id AS id") == []
            assert (await thread_run(client, run_id))["status"] == "error"

    asyncio.run(scenario())


def test_the_writer_is_told_a_private_reason_was_left_out_and_the_retry_keeps_the_day(
    tmp_path, monday
):
    async def scenario():
        async with running(tmp_path) as (app, client):
            household = app.state.wegotchu.household
            run_id, run = await fix(client, TOMORROW)
            plan = run["plans"][0]
            await use_member(app, client, "ellie")
            reply = await client.post(
                f"/plans/{plan['plan_id']}/approve",
                json={
                    "person_id": "ellie",
                    "decision": "decline",
                    "reason": "The clinic offered an appointment from 16:30 to 17:15.",
                },
            )
            assert reply.json()["reason_left_out"] is True
            await asyncio.gather(*app.state.wegotchu.tasks)
            retry = await household.read(
                "MATCH (r:Run)-[:RETRY_OF]->(:Run {id: $id}) "
                "MATCH (r)-[:TRIGGERED_BY]->(:Disruption)-[:AFFECTS]->(c) "
                "RETURN r.status AS status, c.start AS start",
                {"id": run_id},
            )
            assert retry[0]["status"] == "done"
            assert str(retry[0]["start"]).startswith("2026-12-15")

    asyncio.run(scenario())
