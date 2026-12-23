"""S76: private notes can be removed, and an approval reaches the other devices."""

import asyncio

from backend.tests.test_api import running, use_member
from backend.tests.test_decisions import Who, new_plan
from backend.tests.test_onboarding import add_adult, empty_app, join_invite, setup_family

TEXT = "No calls during the school run."


async def note_ids(client):
    return [n["id"] for n in (await client.get("/me/notes")).json()["notes"]]


async def add(client, kind, text=TEXT):
    response = await client.post("/me/notes", json={"kind": kind, "text": text})
    assert response.status_code == 201, response.text
    return response.json()["id"]


def test_removing_a_note_lasts_past_a_reopen(tmp_path):
    async def scenario():
        async with empty_app(tmp_path) as (app, client):
            await setup_family(app, client)
            adult = await add_adult(client)
            token = await join_invite(client, adult["invite_code"])
            client.headers["Authorization"] = "Bearer " + token
            gone = [await add(client, "preference"), await add(client, "limit")]
            kept = await add(client, "limit", "No plans on Sundays")
            for note_id in gone:
                response = await client.delete(f"/me/notes/{note_id}")
                assert response.status_code == 204 and not response.content
            assert await note_ids(client) == [kept]
            assert (await client.delete(f"/me/notes/{gone[0]}")).status_code == 404
        async with empty_app(tmp_path) as (app, client):
            client.headers["Authorization"] = "Bearer " + token
            assert await note_ids(client) == [kept]

    asyncio.run(scenario())


def test_only_the_callers_own_notes_can_be_removed(tmp_path):
    async def scenario():
        async with running(tmp_path) as (app, client):
            mine = await add(client, "limit")
            sarah = dict(client.headers)
            await use_member(app, client, "ellie")
            response = await client.delete(f"/me/notes/{mine}")
            assert response.status_code == 404
            assert TEXT not in response.text
            assert (await client.delete("/me/notes/nothing-here")).status_code == 404
            client.headers.update(sarah)
            assert mine in await note_ids(client)

            store = app.state.wegotchu.private.get("sarah")
            rows = await store.read("MATCH (c:Constraint) RETURN c.id AS id LIMIT 1")
            constraint = rows[0]["id"]
            assert (await client.delete(f"/me/notes/{constraint}")).status_code == 404
            assert await store.read(
                "MATCH (c:Constraint {id: $id}) RETURN c.id AS id", {"id": constraint}
            )
            client.headers.pop("Authorization")
            assert (await client.delete(f"/me/notes/{mine}")).status_code == 401

    asyncio.run(scenario())


def test_an_approval_tells_the_affected_people_and_only_them(tmp_path):
    async def scenario():
        async with running(tmp_path) as (app, client):
            run_id, plan_id, affected = await new_plan(client)
            who = Who(app, client)
            await who(affected[0])
            sent = []
            notifier = app.state.wegotchu.notifier
            notifier.publish = lambda people, event: sent.append((people, event))
            body = {"person_id": affected[0], "decision": "approve"}
            assert (await client.post(f"/plans/{plan_id}/approve", json=body)).status_code == 200
            assert len(sent) == 1
            people, event = sent[0]
            assert sorted(people) == sorted(affected)
            assert event == {"kind": "run_updated", "run_id": run_id, "plan_id": plan_id}

            def broken(*_args):
                raise RuntimeError("notification unavailable")

            notifier.publish = broken
            response = await client.post(f"/plans/{plan_id}/approve", json=body)
            assert response.status_code == 200, response.text

    asyncio.run(scenario())
