"""Fixes from the test and review round over S75 to S85 (board row R1-FIXBACK)."""

import asyncio
import logging
from datetime import datetime, time, timedelta
from zoneinfo import ZoneInfo

import pytest
from backend.app.api import routes
from backend.app.config import LEDGER_HISTORY_ROWS
from backend.tests.test_api import running, use_member
from backend.tests.test_chatgate import _runs, _stored, _untouchable
from icalendar import Calendar, Event

# ---- 7: the ledger lists the caller's own covers -------------------------------------------


def test_ledger_mine_is_the_callers_newest_three_covers(tmp_path):
    async def scenario():
        async with running(tmp_path) as (app, client):
            household = app.state.wegotchu.household
            # More newer covers between others than the family history holds.
            for i in range(LEDGER_HISTORY_ROWS):
                await household.write(
                    "MATCH (a:Person {id: 'william'}), (b:Person {id: 'sarah'}) "
                    "CREATE (a)-[:COVERED_FOR {date: date('2027-03-01'), cost: 1.0, run_id: $r}]->(b)",
                    {"r": f"other-{i}"},
                )
            for day, giver, taker in (
                ("2027-02-04", "ellie", "sarah"),
                ("2027-02-03", "sarah", "ellie"),
                ("2027-02-02", "ellie", "william"),
                ("2027-02-01", "ellie", "sarah"),
            ):
                await household.write(
                    "MATCH (a:Person {id: $a}), (b:Person {id: $b}) "
                    "CREATE (a)-[:COVERED_FOR {date: date($d), cost: 1.0, run_id: $d}]->(b)",
                    {"a": giver, "b": taker, "d": day},
                )
            await use_member(app, client, "ellie")
            body = (await client.get("/ledger")).json()
            assert [(r["date"], r["by_id"], r["for_id"]) for r in body["mine"]] == [
                ("2027-02-04", "ellie", "sarah"),
                ("2027-02-03", "sarah", "ellie"),
                ("2027-02-02", "ellie", "william"),
            ]
            assert set(body["mine"][0]) == set(body["history"][0])
            assert len(body["history"]) == LEDGER_HISTORY_ROWS
            assert all(r["by_id"] == "william" for r in body["history"])

    asyncio.run(scenario())


# ---- 1 and 2: remarks reach the family, and the text is cleaned once ------------------------


def test_remarks_that_look_like_questions_are_posted(tmp_path, monkeypatch):
    _untouchable(monkeypatch)
    remarks = [
        "Thanks, you made my day",
        "Fair enough",
        "the school fair is Saturday",
        "fairy costume for Sophie",
        "Who has Sophie’s jacket?",
        "Why didn’t Emma call me back?",
    ]

    async def scenario():
        async with running(tmp_path) as (app, client):
            for text in remarks:
                reply = (await client.post("/chat", json={"text": text})).json()
                assert reply["kind"] == "message", (text, reply)
            assert await _stored(app) == sorted(remarks)
            for text in ("who is picking up Sophie", "@wegotchu is that fair to Emma?"):
                reply = (await client.post("/chat", json={"text": text})).json()
                assert reply["kind"] == "answer" and reply["rows"], (text, reply)

    asyncio.run(scenario())


def test_clean_text_keeps_words_on_separate_lines_apart():
    from backend.app.agents.disruption import clean_text

    assert clean_text("Hi all\nwegotchu\tcan you help?") == "Hi all wegotchu can you help?"
    assert clean_text("a \u200b b\x00c") == "a bc"


def test_a_question_with_two_spaces_is_answered_not_lost(tmp_path, monkeypatch):
    _untouchable(monkeypatch)

    async def scenario():
        async with running(tmp_path) as (_app, client):
            reply = await client.post("/chat", json={"text": "What’s my  day?"})
            assert reply.status_code == 200, reply.text
            assert reply.json()["kind"] == "answer" and reply.json()["rows"]

    asyncio.run(scenario())


def test_a_question_that_slips_through_without_ai_is_posted(tmp_path, monkeypatch):
    _untouchable(monkeypatch)
    monkeypatch.setattr(routes, "chat_route", lambda *args: "answer")

    async def scenario():
        async with running(tmp_path) as (_app, client):
            reply = await client.post("/chat", json={"text": "hello there"})
            assert reply.status_code == 200, reply.text
            assert reply.json()["kind"] == "message"

    asyncio.run(scenario())


# ---- 3: only a time with nothing else said is a bare time -----------------------------------


@pytest.mark.parametrize("text", ["ok 5pm", "we go at 5pm", "I’m up at 6am", "मैं 18:30 तक आऊँगा"])
def test_a_time_with_words_goes_to_the_family_for_free(tmp_path, monkeypatch, text):
    _untouchable(monkeypatch)

    async def scenario():
        async with running(tmp_path) as (app, client):
            reply = (await client.post("/chat", json={"text": text})).json()
            assert reply["kind"] == "message" and reply["offer"] is True, reply
            assert await _stored(app) == [text]
            assert await _runs(app) == []

    asyncio.run(scenario())


def test_a_bare_time_is_still_taken_as_a_change():
    from backend.app.agents.disruption import is_bare_time

    for text in ("18:30", "6:30 pm?", "5pm!", "17:00 - 18:00"):
        assert is_bare_time(text), text
    for text in ("ok 5pm", "18:30 तक", "no time here", "123"):
        assert not is_bare_time(text), text


# ---- 4: one unreadable plan does not stop the others ----------------------------------------


async def _spoil(household, plan_id):
    await household.write(
        "MATCH (:Plan {id: $id})-[:HAS_CHANGE]->(c:Change) SET c.from_value = '{private note'",
        {"id": plan_id},
    )


def test_a_bad_plan_does_not_stop_the_reminders(tmp_path, caplog):
    from backend.app.planning.reminders import send_due_reminders
    from backend.tests.test_decisions import clone_plan, close_of, new_plan

    async def scenario():
        async with running(tmp_path) as (app, client):
            state = app.state.wegotchu
            _run, plan_id, _ = await new_plan(client)
            close = await close_of(state.household, plan_id)
            await clone_plan(state.household, plan_id, "0-bad")
            await _spoil(state.household, "0-bad")
            with caplog.at_level(logging.WARNING):
                sent = await send_due_reminders(
                    state.household, state.notifier, close - timedelta(minutes=30)
                )
            assert sent >= 1
            assert "0-bad" in caplog.text and "JSONDecodeError" in caplog.text
            assert "private note" not in caplog.text

    asyncio.run(scenario())


def test_a_bad_plan_does_not_stop_the_waiting_retries(tmp_path, monkeypatch, caplog):
    from backend.app.planning import decline

    started = []

    async def next_plan(household, plan_id, now):
        if plan_id == "bad-plan":
            raise ValueError("private note")

    async def start(state, run_id, plan_id, person, reason, hooks):
        started.append(run_id)

    monkeypatch.setattr(decline, "next_plan_id", next_plan)
    monkeypatch.setattr(decline, "start_retry", start)

    async def scenario():
        async with running(tmp_path) as (app, _client):
            state = app.state.wegotchu
            for name, ts in (("bad", "2026-12-15T09:00:00Z"), ("due", "2026-12-15T10:00:00Z")):
                await state.household.write(
                    "CREATE (:Run {id: $run, mode: 'graph'})-[:PROPOSED]->"
                    "(:Plan {id: $plan})-[:APPROVED_BY]->"
                    "(:Approval {person_id: 'emma', decision: 'decline', ts: datetime($ts)})",
                    {"run": name, "plan": name + "-plan", "ts": ts},
                )
            with caplog.at_level(logging.WARNING):
                await decline.retry_waiting(state, None)
            assert started == ["due"]
            assert "bad-plan" in caplog.text and "ValueError" in caplog.text
            assert "private note" not in caplog.text

    asyncio.run(scenario())


# ---- 5: a moved plan keeps the id of its nearest time ---------------------------------------


def test_bare_id_goes_to_the_nearest_time_when_the_stored_start_moved():
    from backend.app.ingest.ics import CommitmentRecord, occurrence_ids

    zone = ZoneInfo("America/Los_Angeles")

    def at(hour, minute=0):
        return datetime(2026, 12, 15, hour, minute, tzinfo=zone)

    records = [
        CommitmentRecord("x", "med", "Medicine", at(h), at(h, 30), "", "sarah") for h in (9, 15)
    ]
    # The 15:00 plan holds the bare id and an applied plan moved it to 15:30.
    ids = {r.start.hour: r.id for r in occurrence_ids(records, {"med|2026-12-15": at(15, 30)})}
    assert ids == {9: "med|2026-12-15|0900", 15: "med|2026-12-15"}


# ---- 6: new occurrences of a private series stay private ------------------------------------


def series(day, hours, days=1):
    calendar = Calendar()
    calendar.add("version", "2.0")
    event = Event()
    event.add("uid", "therapy@test")
    event.add("summary", "Fertility clinic")
    zone = ZoneInfo("America/Los_Angeles")
    event.add("dtstart", datetime.combine(day, time(hours[0]), zone))
    event.add("dtend", datetime.combine(day, time(hours[0], 30), zone))
    event.add("rrule", {"freq": "daily", "byhour": list(hours), "count": days * len(hours)})
    calendar.add_component(event)
    return calendar.to_ical()


# A moved second time of day, a new day, and a second time added to a day.
@pytest.mark.parametrize(
    "first, hours, days", [((9, 15), (9, 16), 1), ((9,), (9,), 2), ((9,), (9, 15), 1)]
)
def test_a_new_occurrence_of_a_busy_only_series_arrives_busy_only(tmp_path, first, hours, days):
    async def scenario():
        async with running(tmp_path) as (app, client):
            state = app.state.wegotchu
            day = state.onboarding.household_day()

            async def sync(data):
                return await state.sources.ingest("sarah", data, replace=True, keep_copy=False)

            await sync(series(day, first))
            for suffix in ["", "|1500"][: len(first)]:
                private = await client.patch(
                    f"/me/commitments/therapy@test|{day}{suffix}", json={"visibility": "busy_only"}
                )
                assert private.status_code == 200, private.text
            embedded = []
            original = state.sources.embedder.embed

            def embed(texts):
                embedded.extend(texts)
                return original(texts)

            state.sources.embedder.embed = embed
            try:
                await sync(series(day, hours, days))
            finally:
                state.sources.embedder.embed = original
            rows = await state.household.read(
                "MATCH (c:Commitment {uid: 'therapy@test'}) "
                "RETURN c.visibility AS v, c.title AS title"
            )
            assert rows == [{"v": "busy_only", "title": "Busy"}] * (len(hours) * days)
            assert set(embedded) == {"Busy"}

    asyncio.run(scenario())


# ---- 9: the closing time names the day when it is not today ---------------------------------


@pytest.mark.parametrize(
    "days_before, shown",
    [
        (0, "{close:%H:%M}"),
        (2, "{close:%a} {close:%H:%M}"),
        (9, "{close.day} {close:%b} {close:%H:%M}"),
    ],
)
def test_closing_text_names_the_day_when_it_is_not_today(tmp_path, days_before, shown):
    from backend.app.thread import plan_card
    from backend.tests.test_decisions import close_of, new_plan

    async def scenario():
        async with running(tmp_path) as (app, client):
            household = app.state.wegotchu.household
            zone = ZoneInfo("America/Los_Angeles")
            _run, plan_id, _ = await new_plan(client)
            close = (await close_of(household, plan_id)).astimezone(zone)
            now = close - timedelta(days=days_before, minutes=30)
            # Nobody is signed in, so the card says why the plan waits.
            card = await plan_card(household, plan_id, "sarah", zone=zone, now=now, signed_in=set())
            assert card["status_text"].endswith(f"It closes at {shown.format(close=close)}.")

    asyncio.run(scenario())


@pytest.mark.parametrize(
    "at, shown",
    [
        ("2026-12-15T21:00", "21:00"),
        ("2026-12-16T09:00", "Wed 09:00"),
        ("2026-12-21T09:00", "Mon 09:00"),
        ("2026-12-22T09:00", "22 Dec 09:00"),
        ("2027-01-09T09:00", "9 Jan 09:00"),
    ],
)
def test_day_time_names_the_day_against_the_households_date(at, shown):
    from backend.app.thread import day_time

    zone = ZoneInfo("America/Los_Angeles")
    # 18:00 on Tue 15 Dec in Los Angeles is already Wed 16 Dec in UTC.
    now = datetime(2026, 12, 16, 2, 0, tzinfo=ZoneInfo("UTC"))
    assert day_time(datetime.fromisoformat(at).replace(tzinfo=zone), now) == shown
