import asyncio

import pytest
from backend.tests.test_api import running, use_member
from backend.tests.test_e2e import approve_all, run_to_done


async def approvals(household, plan_id):
    return await household.read(
        "MATCH (:Plan {id: $id})-[:APPROVED_BY]->(a:Approval) RETURN a.person_id AS person, a.decision AS decision ORDER BY person",
        {"id": plan_id},
    )


def test_new_overlap_blocks_apply_without_changed_versions(tmp_path):
    async def scenario():
        async with running(tmp_path) as (app, client):
            run_id, _ = await run_to_done(client)
            plan = await approve_all(app, client, run_id)
            household = app.state.wegotchu.household
            query = "MATCH (:Plan {id: $id})-[:HAS_CHANGE]->(ch:Change) MATCH (c:Commitment {id: ch.commitment_id}) RETURN c.id AS id, c.version AS version ORDER BY id"
            params = {"id": plan["plan_id"]}
            before = await household.read(query, params)
            assert before
            await use_member(app, client, "william")
            day = app.state.wegotchu.onboarding.household_day().isoformat()
            response = await client.post(
                "/me/commitments",
                json={
                    "title": "Dentist",
                    "start": day + "T16:30:00",
                    "end": day + "T17:15:00",
                    "place_id": "clinic",
                    "repeat": "none",
                },
            )
            assert response.status_code == 201, response.text
            assert await household.read(query, params) == before
            response = await client.post(f"/plans/{plan['plan_id']}/apply")
            assert response.status_code == 409
            assert (
                response.json()["detail"]
                == "Something in the calendars changed since this plan was made. Ask wegotchu again."
            )
            assert await household.read(query, params) == before
            assert await household.read(
                "MATCH (p:Plan {id: $id}) RETURN coalesce(p.applied, false) AS applied", params
            ) == [{"applied": False}]
            export = (await client.get("/export/william.ics")).text
            from icalendar import Calendar

            ride = next(
                event
                for event in Calendar.from_ical(export).walk("VEVENT")
                if "ellie-ride@wegotchu" in str(event.get("UID"))
            )
            assert ride.decoded("DTSTART").strftime("%H:%M") != "16:30"

    asyncio.run(scenario())


def test_no_decision_after_apply(tmp_path):
    async def scenario():
        async with running(tmp_path) as (app, client):
            run_id, _ = await run_to_done(client)
            plan = await approve_all(app, client, run_id)
            await use_member(app, client, "william")
            path = f"/plans/{plan['plan_id']}"
            assert (await client.post(path + "/apply")).status_code == 200
            before = await approvals(app.state.wegotchu.household, plan["plan_id"])
            for decision in ("decline", "approve"):
                response = await client.post(
                    path + "/approve", json={"person_id": "william", "decision": decision}
                )
                assert response.status_code == 409
                assert await approvals(app.state.wegotchu.household, plan["plan_id"]) == before
            assert (await client.post(path + "/apply")).status_code == 409
            assert (
                "DTSTART;TZID=America/Los_Angeles:20261215T163000"
                in (await client.get("/export/william.ics")).text
            )

    asyncio.run(scenario())


def test_approval_waits_for_decision_lock_and_can_change_before_apply(tmp_path):
    async def scenario():
        async with running(tmp_path) as (app, client):
            run_id, _ = await run_to_done(client)
            run = (await client.get(f"/runs/{run_id}")).json()
            plan_id = run["plans"][0]["plan_id"]
            await use_member(app, client, "william")
            await app.state.plan_decision_lock.acquire()
            task = asyncio.create_task(
                client.post(
                    f"/plans/{plan_id}/approve",
                    json={"person_id": "william", "decision": "approve"},
                )
            )
            try:
                with pytest.raises(TimeoutError):
                    await asyncio.wait_for(asyncio.shield(task), 0.2)
            finally:
                app.state.plan_decision_lock.release()
                response = await task
            assert response.status_code == 200
            response = await client.post(
                f"/plans/{plan_id}/approve", json={"person_id": "william", "decision": "decline"}
            )
            assert response.status_code == 200
            assert await approvals(app.state.wegotchu.household, plan_id) == [
                {"person": "william", "decision": "decline"}
            ]

    asyncio.run(scenario())
