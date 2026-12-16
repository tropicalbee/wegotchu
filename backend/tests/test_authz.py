import asyncio

from backend.app.api.deps import RunRecord
from backend.tests.test_api import running, use_member
from backend.tests.test_e2e import approve_all, run_to_done


def test_apply_requires_affected_member_or_admin(tmp_path):
    async def scenario():
        async with running(tmp_path) as (app, client):
            run_id, _ = await run_to_done(client)
            plan = await approve_all(app, client, run_id)
            assert "emma" not in plan["affected_people"]
            await use_member(app, client, "emma")
            response = await client.post(f"/plans/{plan['plan_id']}/apply")
            assert response.status_code == 403
            assert response.json()["detail"] == "person scope denied"
            rows = await app.state.wegotchu.household.read(
                "MATCH (p:Plan {id: $id}) RETURN p.applied AS applied", {"id": plan["plan_id"]}
            )
            assert rows and not rows[0]["applied"]
            assert (await client.post("/plans/unknown/apply")).status_code == 404
            await use_member(app, client, "ellie")
            assert (await client.post(f"/plans/{plan['plan_id']}/apply")).status_code == 200

    asyncio.run(scenario())


def test_travel_requires_admin_and_idle_run(tmp_path):
    async def scenario():
        async with running(tmp_path) as (app, client):
            state = app.state.wegotchu
            admin_headers = dict(client.headers)
            query = "MATCH (a:Location)-[t:TRAVEL]->(b:Location) WHERE (a.id='school' AND b.id='clinic') OR (a.id='clinic' AND b.id='school') RETURN a.id AS source, b.id AS target, t.minutes AS minutes ORDER BY source"
            before = await state.household.read(query)
            assert len(before) == 2
            await use_member(app, client, "emma")
            body = {"from_id": "school", "to_id": "clinic", "minutes": 27}
            assert (await client.put("/household/travel", json=body)).status_code == 403
            assert await state.household.read(query) == before
            client.headers.update(admin_headers)
            assert (await client.put("/household/travel", json=body)).status_code == 200
            after = await state.household.read(query)
            assert [r["minutes"] for r in after] == [27, 27]
            state.runs["x"] = RunRecord("x")
            assert (
                await client.put("/household/travel", json={**body, "minutes": 35})
            ).status_code == 409
            assert await state.household.read(query) == after
            state.runs["x"].finished = True

    asyncio.run(scenario())
