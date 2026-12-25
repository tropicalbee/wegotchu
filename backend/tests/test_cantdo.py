""" "I can't pick up Sophie": the event stays and someone else takes it."""

import asyncio
from datetime import date

import httpx
import pytest
from backend.app.agents.disruption import match_disruption, says_cannot
from backend.app.agents.person import AgentRequest, PersonAgent
from backend.app.embed.embedder import HashEmbedder
from backend.app.llm.client import AILimitReached, CallLog, OpenAICompatLLM
from backend.app.planning.cascade import new_violations
from backend.app.planning.models import CommitmentChange, PlanChange
from backend.tests.test_api import running, use_member
from backend.tests.test_supports import RIDE, Stub, approve_and_apply, fix, ride

PICKUP = "Sophie school pickup"


@pytest.mark.parametrize(
    "text, cannot",
    [
        ("I can't pick up Sophie today", True),
        ("I can\u2019t do Sophie's school pickup", True),
        ("I cannot collect her", True),
        ("I can not do the pickup", True),
        ("I won't be able to drive Ellie", True),
        ("unable to make the pickup", True),
        ("I'm not able to take her", True),
        ("I couldn't make it to the school run", True),
        ("Someone else needs to pick up Sophie", True),
        ("somebody else has to drive today", True),
        ("Can someone else do the pickup?", True),
        ("I'm stuck and can't get Sophie", True),
        ("Sophie's pickup is cancelled", False),
        ("The pickup is off, I can't believe it", False),
        ("No school today so I can't pick her up", False),
        ("The pickup isn't happening", False),
        ("I can't do 16:00, the appointment moved", False),
        ("Sarah's weekly sync is running till 18:30", False),
    ],
)
def test_the_words_of_someone_who_cannot(text, cannot):
    assert says_cannot(text) is cannot


@pytest.mark.parametrize(
    "text, reporter, title, kind, dropped",
    [
        ("I can't pick up Sophie today", "sarah", PICKUP, "cover", "sarah"),
        ("I can't do Sophie's school pickup", "william", PICKUP, "cover", "sarah"),
        ("William can't drive Ellie today", "sarah", RIDE, "cover", "william"),
        ("I can't take Ellie to her clinic appointment", "william", RIDE, "cover", "william"),
        # Nobody else needs these: they stay what the model says.
        ("I can't go to the gym", "emma", "Gym", "cancel", None),
        ("I can't make my clinic appointment", "ellie", "Clinic appointment", "cancel", None),
    ],
)
def test_cover_is_for_what_somebody_else_needs(
    household_store, text, reporter, title, kind, dropped
):
    async def scenario():
        household = await household_store()
        try:
            hit = await match_disruption(
                household,
                HashEmbedder(),
                Stub(kind="cancel"),
                text,
                day=date(2026, 12, 15),
                reporter=reporter,
            )
            assert (hit.title, hit.change.kind, hit.dropped_person) == (title, kind, dropped)
        finally:
            await household.close()

    asyncio.run(scenario())


async def owner(app, title):
    rows = await app.state.wegotchu.household.read(
        "MATCH (c:Commitment {title: $title}) RETURN c.owner_id AS owner", {"title": title}
    )
    return [r["owner"] for r in rows]


@pytest.mark.parametrize(
    "text", ["I can't pick up Sophie today", "I can't do Sophie's school pickup"]
)
def test_the_pickup_stays_and_someone_else_takes_it(tmp_path, text):
    async def scenario():
        async with running(tmp_path) as (app, client):
            run, item = await fix(client, text)
            assert item["plan_ids"], item
            plan = next(p for p in run["plans"] if p["plan_id"] == item["plan_ids"][0])
            await approve_and_apply(app, client, plan)
            (taker,) = await owner(app, PICKUP)  # still there
            assert taker in ("william", "emma")
            covers = await app.state.wegotchu.household.read(
                "MATCH (p:Person)-[c:COVERED_FOR {run_id: $run}]->(o:Person) "
                "RETURN p.id AS by, o.id AS for",
                {"run": run["run_id"] if "run_id" in run else item["run_id"]},
            )
            assert covers == [{"by": taker, "for": "sarah"}]

    asyncio.run(scenario())


def test_the_drive_is_handed_over_with_what_hangs_on_it(tmp_path):
    async def scenario():
        async with running(tmp_path) as (app, client):
            # Only Emma can drive then; without her recent covers fairness does not rule her out.
            await app.state.wegotchu.household.write(
                "MATCH (:Person {id: 'emma'})-[c:COVERED_FOR]->() DELETE c"
            )
            await use_member(app, client, "william")
            run, item = await fix(client, "I can't drive Ellie today")
            assert item["plan_ids"], item
            plan = next(p for p in run["plans"] if p["plan_id"] == item["plan_ids"][0])
            await approve_and_apply(app, client, plan)
            (driver,) = await owner(app, RIDE)
            assert driver in ("sarah", "emma")
            assert await ride(app) == [("16:45", "18:15")]
            rows = await app.state.wegotchu.household.read(
                "MATCH (:Commitment {title: 'Clinic appointment'})-[r:REQUIRES]->(p:Person) "
                "RETURN p.id AS id, r.capability AS capability"
            )
            assert rows == [{"id": driver, "capability": "driver"}]

    asyncio.run(scenario())


def test_a_decline_and_its_retry_never_ask_the_one_who_dropped_out(tmp_path):
    async def scenario():
        async with running(tmp_path) as (app, client):
            household = app.state.wegotchu.household
            run, item = await fix(client, "I can't pick up Sophie today")
            plan = next(p for p in run["plans"] if p["plan_id"] == item["plan_ids"][0])
            taker = next(c["to_person_id"] for c in plan["changes"] if c["kind"] == "reassign")
            await use_member(app, client, taker)
            reply = await client.post(
                f"/plans/{plan['plan_id']}/approve",
                json={"person_id": taker, "decision": "decline"},
            )
            assert reply.status_code == 200, reply.text
            await asyncio.gather(*app.state.wegotchu.tasks)
            rows = await household.read(
                "MATCH (:Run)-[:PROPOSED]->(:Plan)-[:HAS_CHANGE]->(c:Change {kind: 'reassign'}) "
                "RETURN c.to_value AS to"
            )
            assert rows and not any('"sarah"' in str(r["to"]) for r in rows), rows

    asyncio.run(scenario())


def test_no_plan_is_never_good_news_or_a_working_day(tmp_path, monkeypatch):
    from backend.app.agents import tools

    async def nobody(*_args):
        return []

    monkeypatch.setattr(tools, "find_candidates", nobody)

    async def scenario():
        async with running(tmp_path) as (app, client):
            _run, item = await fix(client, "I can't pick up Sophie today")
            assert item["summary"] == (
                f"We couldn't find a fix for {PICKUP} yet. It still needs someone."
            )
            household = app.state.wegotchu.household
            trigger = PlanChange(kind="cover", commitment_id=(await ids(household))[PICKUP])
            left = await new_violations(household, date(2026, 12, 15), trigger)
            assert [v.rule for v in left] == ["needs_cover"]

    asyncio.run(scenario())


async def ids(household):
    rows = await household.read("MATCH (c:Commitment) RETURN c.id AS id, c.title AS title")
    return {r["title"]: r["id"] for r in rows}


def test_a_moved_pickup_that_clashes_needs_someone_else(tmp_path):
    async def scenario():
        async with running(tmp_path) as (app, client):
            # Emma has not been covering lately, so fairness does not rule her out here.
            await app.state.wegotchu.household.write(
                "MATCH (:Person {id: 'emma'})-[c:COVERED_FOR]->() DELETE c"
            )
            run, item = await fix(client, "Sophie's school pickup is moved to 17:00")
            assert item["plan_ids"], item
            plan = next(p for p in run["plans"] if p["plan_id"] == item["plan_ids"][0])
            await approve_and_apply(app, client, plan)
            assert (await owner(app, PICKUP))[0] != "sarah"

    asyncio.run(scenario())


def test_the_baseline_may_say_nothing_has_to_change(tmp_path, monkeypatch):
    from backend.app.llm import mock

    monkeypatch.setattr(
        mock, "_baseline_plan", lambda _user: {"changes": None, "explanation": "Nothing to do."}
    )

    async def scenario():
        async with running(tmp_path) as (_app, client):
            started = await client.post(
                "/runs", json={"text": "Emma's gym is cancelled", "mode": "baseline"}
            )
            events = (await client.get(f"/runs/{started.json()['run_id']}/stream")).text
            assert '"status": "ok"' in events and '"valid": null' in events, events

    asyncio.run(scenario())


@pytest.mark.parametrize(
    "headers, body",
    [
        ({}, {"error": {"message": "Rate limit reached. Please try again in 14m24s."}}),
        ({"retry-after": "864"}, {"error": {"message": "Rate limit reached."}}),
        # Gemini answers with a list, and can name a short wait for a limit that lasts all day.
        ({}, [{"error": {"message": "Quota exceeded.\nPlease retry in 9h12m4.5s."}}]),
        (
            {},
            [
                {
                    "error": {
                        "message": "Quota exceeded.\nPlease retry in 4.877565622s.",
                        "details": [{"quotaId": "GenerateRequestsPerDayPerProjectPerModel"}],
                    }
                }
            ],
        ),
    ],
)
def test_a_long_wait_stops_at_once(headers, body):
    calls = []

    def limited(request):
        calls.append(request)
        return httpx.Response(429, headers=headers, json=body)

    async def scenario():
        async with httpx.AsyncClient(transport=httpx.MockTransport(limited)) as client:
            llm = OpenAICompatLLM("groq", "m", "k", CallLog(5), http_client=client)
            with pytest.raises(AILimitReached):
                await llm.complete_json(
                    purpose="p", system="s", user="u", schema=CommitmentChange, agent="a"
                )

    asyncio.run(scenario())
    assert len(calls) == 1


def test_the_thread_and_the_chat_say_the_limit_is_used_up(tmp_path, monkeypatch):
    from backend.app.api import routes

    async def used_up(*_args, **_kwargs):
        raise AILimitReached

    monkeypatch.setattr(routes, "run_graph", used_up)
    monkeypatch.setattr(routes, "sort_message", used_up)

    async def scenario():
        async with running(tmp_path) as (_app, client):
            words = str(AILimitReached())
            chat = await client.post("/chat", json={"text": "@wegotchu hello there"})
            assert (chat.status_code, chat.json()["detail"]) == (502, words)
            _run, item = await fix(client, "Emma's gym is cancelled")
            assert item["summary"] == words

    asyncio.run(scenario())


@pytest.mark.parametrize("kind, cid", [("cover", "mine"), ("drop", "someone-elses")])
def test_a_helpers_bad_counter_is_asked_again_then_left_out(
    household_store, private_store, kind, cid
):
    calls = []

    class Wrong:
        async def complete_json(self, *, user, schema, **_):
            calls.append(user)
            shown = schema.model_json_schema()["$defs"]["PlanChange"]["properties"]
            assert shown["kind"]["enum"] == ["move", "drop"]
            gym = "emma-gym@wegotchu|2026-12-15"
            return schema.model_validate(
                {
                    "decision": "ACCEPT",
                    "public_text": "I can make room.",
                    "counter_changes": [
                        {"kind": kind, "commitment_id": gym if cid == "mine" else cid}
                    ],
                }
            )

    async def scenario():
        household = await household_store()
        emma = private_store("emma")
        await emma.start()
        try:
            reply = await PersonAgent("emma", emma, household, Wrong()).handle(
                AgentRequest(
                    run_id="r",
                    round=1,
                    commitment_id="sophie-pickup@wegotchu|2026-12-15",
                    capability="driver",
                    ask="Can you cover this commitment?",
                )
            )
            assert (reply.decision, reply.counter_changes, len(calls)) == ("ACCEPT", [], 2)
        finally:
            await emma.close()
            await household.close()

    asyncio.run(scenario())
