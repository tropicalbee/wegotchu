"""What an event depends on (the ride) goes along when it moves or is cancelled."""

import asyncio
import json
from datetime import date, datetime, timedelta
from zoneinfo import ZoneInfo

import pytest
from backend.app.agents.disruption import NoMatch, match_disruption
from backend.app.config import Settings
from backend.app.embed.embedder import HashEmbedder
from backend.app.planning.models import CommitmentChange
from backend.app.thread import UNCLEAR
from backend.scripts.evaluate import evaluate_scenario
from backend.tests.test_api import running, use_member

APPOINTMENT = "Ellie's clinic appointment "
RIDE = "Drive Ellie to appointment"


async def fix(client, text):
    reply = (await client.post("/chat", json={"text": text, "find_fix": True})).json()
    assert reply["kind"] == "change", reply
    run_id = reply["run_id"]
    assert (await client.get(f"/runs/{run_id}/stream")).status_code == 200
    run = (await client.get(f"/runs/{run_id}")).json()
    items = (await client.get("/thread")).json()["items"]
    return run, next(i for i in items if i.get("run_id") == run_id)


async def ride(app):
    rows = await app.state.wegotchu.household.read(
        "MATCH (c:Commitment {title: $title}) RETURN c.start AS start, c.end AS end",
        {"title": RIDE},
    )
    return [(str(r["start"])[11:16], str(r["end"])[11:16]) for r in rows]


async def approve_and_apply(app, client, plan):
    for person in plan["affected_people"]:
        await use_member(app, client, person)
        reply = await client.post(
            f"/plans/{plan['plan_id']}/approve", json={"person_id": person, "decision": "approve"}
        )
        assert reply.status_code == 200, reply.text
    applied = await client.post(f"/plans/{plan['plan_id']}/apply")
    assert applied.status_code == 200, applied.text


@pytest.mark.parametrize(
    "change, after",
    [
        ("moved to 16:30", [("16:15", "17:45")]),
        ("moved to 17:30", [("17:15", "18:45")]),
        ("is cancelled", []),
    ],
)
def test_the_ride_follows_the_appointment(tmp_path, change, after):
    async def scenario():
        async with running(tmp_path) as (app, client):
            run, item = await fix(client, APPOINTMENT + change)
            assert "Good news" not in item["summary"], item
            assert item["plan_ids"], item
            plan = next(p for p in run["plans"] if p["plan_id"] == item["plan_ids"][0])
            assert "william" in plan["affected_people"]
            await approve_and_apply(app, client, plan)
            assert await ride(app) == after

    asyncio.run(scenario())


@pytest.mark.parametrize(
    "text",
    [
        APPOINTMENT + "is running till 18:30",  # the start stays, so the ride is fine
        "Emma's gym is cancelled",  # nothing goes with it
    ],
)
def test_nothing_to_fix_is_good_news(tmp_path, text):
    async def scenario():
        async with running(tmp_path) as (app, client):
            _run, item = await fix(client, text)
            assert item["summary"].startswith("Good news"), item
            assert await ride(app) == [("16:45", "18:15")]

    asyncio.run(scenario())


def test_an_owner_who_cannot_leaves_it_needing_someone(tmp_path):
    async def scenario():
        async with running(tmp_path) as (app, client):
            private = app.state.wegotchu.private["william"]
            await private.write("MATCH (c:Constraint) SET c.flexibility = 'fixed'")
            _run, item = await fix(client, APPOINTMENT + "moved to 16:30")
            assert item["plan_ids"] == []
            assert (
                item["summary"] == f"We couldn't find a fix for {RIDE} yet. It still needs someone."
            )

    asyncio.run(scenario())


def test_a_newly_broken_rule_is_never_good_news(tmp_path):
    async def scenario():
        async with running(tmp_path) as (_app, client):
            # The ride moves past the appointment: the cascade finds nothing, the rule does.
            _run, item = await fix(client, "William's drive for Ellie moved to 17:30")
            assert (
                item["summary"] == f"We couldn't find a fix for {RIDE} yet. It still needs someone."
            )

    asyncio.run(scenario())


def test_evaluation_row_with_nothing_to_fix(tmp_path):
    settings = Settings(_env_file=None, llm_provider="mock", embeddings="mock")
    row = asyncio.run(evaluate_scenario("Emma's gym is cancelled", tmp_path / "s", settings))
    assert row["fix_needed"] is False
    assert row["graph"]["proposed"] is False
    assert row["graph"]["day_works"] is True
    assert row["graph"]["error"] is None


@pytest.mark.parametrize(
    "text, title",
    [
        ("Sophie's school pickup is moved to 17:00", "Sophie school pickup"),
        ("Sophie's pickup is cancelled", "Sophie school pickup"),
        ("Sophie's school is closed", "School"),
        ("Ellie's appointment got cancelled", "Clinic appointment"),
        ("Sarah's weekly sync is running late", "Weekly sync"),
        ("my weekly sync is running late", "Weekly sync"),
        ("Sarah's meeting is running late", None),  # no shared word: the hash matcher asks
    ],
)
def test_the_matcher_finds_the_event_the_words_name(household_store, text, title):
    async def scenario():
        household = await household_store()
        try:
            try:
                hit = await match_disruption(
                    household,
                    HashEmbedder(),
                    Stub(kind="cancel"),
                    text,
                    day=date(2026, 12, 15),
                    reporter="sarah",
                )
            except NoMatch:
                assert title is None
            else:
                assert hit.title == title
        finally:
            await household.close()

    asyncio.run(scenario())


class Stub:
    """A live model's parse of the disruption: schema-valid, not always usable."""

    provider = "stub"

    def __init__(self, **change):
        self.change = change

    async def complete_json(self, **_):
        return CommitmentChange(**self.change)


AT_17 = datetime(2026, 12, 15, 17, 0, tzinfo=ZoneInfo("America/Los_Angeles"))


@pytest.mark.parametrize(
    "change",
    [{"kind": "move", "new_start": AT_17}, {"kind": "extend", "new_start": AT_17}],
)
def test_a_move_with_no_end_keeps_the_length(household_store, change):
    async def scenario():
        household = await household_store()
        try:
            hit = await match_disruption(
                household,
                HashEmbedder(),
                Stub(**change),
                "Ellie's clinic appointment moved",
                day=date(2026, 12, 15),
            )
            assert (hit.change.kind, hit.change.new_end) == ("move", AT_17 + timedelta(hours=1))
        finally:
            await household.close()

    asyncio.run(scenario())


def test_a_change_with_no_time_ends_the_run_without_a_crash(tmp_path, monkeypatch):
    from backend.app.llm import mock

    monkeypatch.setattr(mock, "_parse_disruption", lambda _user: {"kind": "move"})

    async def scenario():
        async with running(tmp_path) as (_app, client):
            _run_id = (await client.post("/runs", json={"text": APPOINTMENT + "moved"})).json()[
                "run_id"
            ]
            events = (await client.get(f"/runs/{_run_id}/stream")).text
            assert "AttributeError" not in events
            items = (await client.get("/thread")).json()["items"]
            assert items[-1]["summary"] == UNCLEAR

    asyncio.run(scenario())


def counters_at_round_one(reply):
    """William answers the first ask with a ride moved past the appointment, as a live model did."""

    def answer(user):
        if not user.startswith("PERSON_ID: william") or '"round": 1' not in user:
            return reply(user)
        ride_id = json.loads(user.split("## commitments\n")[1].split("\n## ")[0])
        ride_id = next(c["id"] for c in ride_id if c["title"] == RIDE)
        return {
            "decision": "COUNTER",
            "public_text": "I can if my drive moves.",
            "flexibility": {ride_id: "movable"},
            "counter_changes": [
                {
                    "kind": "move",
                    "commitment_id": ride_id,
                    "new_start": "2026-12-15T18:30:00-08:00",
                    "new_end": "2026-12-15T20:00:00-08:00",
                }
            ],
        }

    return answer


def test_a_counter_that_breaks_a_rule_does_not_stop_the_plain_cover(tmp_path, monkeypatch):
    from backend.app.llm import mock

    monkeypatch.setattr(mock, "_person_reply", counters_at_round_one(mock._person_reply))

    async def scenario():
        async with running(tmp_path) as (_app, client):
            run, item = await fix(client, "Sarah's weekly sync is running till 18:30")
            assert item["plan_ids"], item
            assert run["plans"]

    asyncio.run(scenario())


@pytest.mark.parametrize(
    "change, question",
    [
        ("is cancelled", "The event this belongs to was cancelled, so it is no longer needed."),
        (
            "moved to 16:30",
            "The event this belongs to moved to 16:30. Can this move with it, to 16:15?",
        ),
    ],
)
def test_the_supports_owner_is_told_why(tmp_path, change, question):
    async def scenario():
        async with running(tmp_path) as (app, client):
            await fix(client, APPOINTMENT + change)
            rows = await app.state.wegotchu.household.read(
                "MATCH (m:Message {to_agent: 'william', kind: 'request'}) "
                "RETURN m.public_text AS text"
            )
            assert any(r["text"].startswith(question) for r in rows), rows

    asyncio.run(scenario())
