"""Someone who has covered too often is asked only when a person would be left without help."""

import asyncio

import pytest
from backend.app.planning.score import owes_break
from backend.tests.test_api import running, use_member
from backend.tests.test_supports import approve_and_apply, fix

MOVED = "Sophie's school pickup is moved to 17:00"
MAIN = "Sarah's weekly sync is running till 18:30"
ASKED = (
    "You have helped a lot lately, and everyone else was tried first. "
    "Could you, just this once? It is okay to say no."
)


async def read(app, query, **params):
    return await app.state.wegotchu.household.read(query, params)


async def asked_as_last_resort(app, run_id):
    rows = await read(
        app,
        "MATCH (:Run {id: $run})-[:HAS_MESSAGE]->(m:Message {kind: 'request'}) "
        "WHERE m.public_text = $text RETURN m.to_agent AS to",
        run=run_id,
        text=ASKED,
    )
    return [r["to"] for r in rows]


def chosen(run, item):
    return next(p for p in run["plans"] if p["plan_id"] == item["plan_ids"][0])


def test_a_stranded_child_gets_a_last_resort_then_a_break(tmp_path):
    async def scenario():
        async with running(tmp_path) as (app, client):
            run, item = await fix(client, MOVED)
            assert item["summary"] == (
                "Nobody else can take Sophie school pickup, so we're asking Emma, "
                "who has helped a lot lately."
            )
            assert await asked_as_last_resort(app, item["run_id"]) == ["emma"]
            plan = chosen(run, item)
            await use_member(app, client, "emma")
            card = (await client.get(f"/plans/{plan['plan_id']}/card")).json()
            assert plan["last_resort"] is True
            assert card["last_resort"] is True
            emma = {"person_id": "emma", "name": "Emma"}
            assert card["last_resort_person"] == emma
            inbox = (await client.get("/me/inbox")).json()["items"]
            assert [(i["last_resort"], i["last_resort_person"]) for i in inbox] == [(True, emma)]
            why = (await client.get(f"/runs/{item['run_id']}/why/emma")).json()["path_text"]
            assert "nobody else can this time" in why

            await approve_and_apply(app, client, plan)
            edges = await read(
                app,
                "MATCH (p:Person)-[c:COVERED_FOR {run_id: $run}]->() "
                "RETURN p.id AS id, c.last_resort AS last_resort",
                run=item["run_id"],
            )
            assert edges == [{"id": "emma", "last_resort": True}]
            items = (await client.get("/thread")).json()["items"]
            assert items[-1]["summary"] == (
                "Calendars are updated. Emma stepped in again. Who can take the next one?"
            )
            household = app.state.wegotchu.household
            # Far in the future her load is gone, the break is not: it ends when others cover.
            assert await owes_break(household, "emma")
            assert await emma_overloaded(client)
            await household.write(
                "MATCH (a:Person {id: 'william'}), (b:Person {id: 'sarah'}) "
                "CREATE (a)-[:COVERED_FOR {date: date('2026-12-16'), cost: 2, run_id: 'x', "
                "at: datetime('2099-01-01T00:00:00Z')}]->(b)"
            )
            assert not await owes_break(household, "emma")

    asyncio.run(scenario())


async def emma_overloaded(client):
    people = (await client.get("/ledger")).json()["people"]
    return next(p["overloaded"] for p in people if p["person_id"] == "emma")


def test_a_fair_plan_leaves_emma_alone(tmp_path):
    async def scenario():
        async with running(tmp_path) as (app, client):
            run, item = await fix(client, MAIN)
            plan = chosen(run, item)
            takers = {c["to_person_id"] for c in plan["changes"] if c["kind"] == "reassign"}
            assert takers == {"william"}
            assert any(c["kind"] == "move" for c in plan["changes"])
            assert await asked_as_last_resort(app, item["run_id"]) == []
            card = (await client.get(f"/plans/{plan['plan_id']}/card")).json()
            assert (card["last_resort"], card["last_resort_person"]) == (False, None)

    asyncio.run(scenario())


def test_nobody_stranded_stays_strict(tmp_path):
    async def scenario():
        async with running(tmp_path) as (app, client):
            # Nobody is a child or a non-driver here once Sophie may drive.
            await app.state.wegotchu.household.write(
                "MATCH (p:Person {id: 'sophie'}) SET p.is_dependent = false, p.can_drive = true"
            )
            _run, item = await fix(client, MOVED)
            assert item["plan_ids"] == []
            assert await asked_as_last_resort(app, item["run_id"]) == []

    asyncio.run(scenario())


def test_an_adult_who_cannot_drive_counts_as_stranded(tmp_path):
    async def scenario():
        async with running(tmp_path) as (app, client):
            await use_member(app, client, "william")
            run, item = await fix(client, "I can't drive Ellie today")
            assert chosen(run, item)["last_resort"] is True, item
            assert await asked_as_last_resort(app, item["run_id"]) == ["emma"]

    asyncio.run(scenario())


def test_no_ends_the_run_and_the_retry_does_not_ask_again(tmp_path):
    async def scenario():
        async with running(tmp_path) as (app, client):
            run, item = await fix(client, MOVED)
            plan = chosen(run, item)
            await use_member(app, client, "emma")
            reply = await client.post(
                f"/plans/{plan['plan_id']}/approve",
                json={"person_id": "emma", "decision": "decline"},
            )
            assert reply.status_code == 200, reply.text
            await asyncio.gather(*app.state.wegotchu.tasks)
            retries = await read(
                app,
                "MATCH (r:Run)-[:RETRY_OF]->(:Run {id: $id}) RETURN r.id AS id",
                id=item["run_id"],
            )
            assert retries and await asked_as_last_resort(app, retries[0]["id"]) == []

    asyncio.run(scenario())


def test_an_invalid_plan_is_never_offered(tmp_path):
    async def scenario():
        async with running(tmp_path) as (app, client):
            # Emma's gym can no longer be dropped, so her cover breaks a rule.
            await app.state.wegotchu.private["emma"].write(
                "MATCH (c:Constraint) SET c.flexibility = 'fixed'"
            )
            _run, item = await fix(client, MOVED)
            assert item["plan_ids"] == []
            assert await asked_as_last_resort(app, item["run_id"]) == []

    asyncio.run(scenario())


# Emma with nothing recent except one last resort: her load and count are low.
JUST_HELPED = (
    "MATCH (e:Person {id: 'emma'}), (s:Person {id: 'sarah'}) "
    "CREATE (e)-[:COVERED_FOR {date: date('2026-12-14'), cost: 2, run_id: 'lr', "
    "at: datetime('2026-12-14T12:00:00Z'), last_resort: true}]->(s)"
)
SOMEONE_ELSE_SINCE = (
    "MATCH (w:Person {id: 'william'}), (s:Person {id: 'sarah'}) "
    "CREATE (w)-[:COVERED_FOR {date: date('2026-12-14'), cost: 2, run_id: 'w', "
    "at: datetime('2026-12-14T18:00:00Z')}]->(s)"
)
NOBODY_STRANDED = "MATCH (p:Person {id: 'sophie'}) SET p.is_dependent = false, p.can_drive = true"


@pytest.mark.parametrize(
    "since, offered",
    [
        ([NOBODY_STRANDED], None),  # due a break: left out
        ([], True),  # due a break, asked only so that nobody is stranded
        ([NOBODY_STRANDED, SOMEONE_ELSE_SINCE], False),  # someone else covered: free again
    ],
)
def test_a_break_holds_until_someone_else_covers(tmp_path, since, offered):
    async def scenario():
        async with running(tmp_path) as (app, client):
            household = app.state.wegotchu.household
            await household.write("MATCH (:Person {id: 'emma'})-[c:COVERED_FOR]->() DELETE c")
            for statement in (JUST_HELPED, *since):
                await household.write(statement)
            run, item = await fix(client, MOVED)
            if offered is None:
                assert item["plan_ids"] == []
                return
            plan = chosen(run, item)
            takers = {c["to_person_id"] for c in plan["changes"] if c["kind"] == "reassign"}
            assert (takers, plan["last_resort"]) == ({"emma"}, offered)

    asyncio.run(scenario())
