import asyncio
from datetime import UTC, datetime, timedelta

import pytest
from backend.app.api.deps import RunRecord
from backend.app.planning.candidates import find_candidates
from backend.tests.test_api import running, use_member
from backend.tests.test_e2e import run_to_done


async def guest(client, name="Visitor"):
    response = await client.post("/demo/guest", json={"name": name})
    assert response.status_code == 200, response.text
    return response.json()


async def identity_counts(app):
    state = app.state.wegotchu
    return (
        await state.household.read("MATCH (p:Person) RETURN count(p) AS n"),
        await state.auth.auth.read("MATCH (t:Token) RETURN count(t) AS n"),
    )


def test_guests_excluded_from_candidates_and_seed_plans(tmp_path):
    async def scenario():
        async with running(tmp_path, demo_guests=True) as (app, client):
            household = app.state.wegotchu.household
            pickup = "sophie-pickup@wegotchu|2026-12-15"
            before = {c.person_id for c in await find_candidates(household, pickup, "driver")}
            admitted = await guest(client)
            candidates = {c.person_id for c in await find_candidates(household, pickup, "driver")}
            assert candidates == before and admitted["person_id"] not in candidates
            assert {"william", "emma"} <= candidates
            run_id, _ = await run_to_done(client)
            plans = (await client.get(f"/runs/{run_id}")).json()["plans"]
            assert plans and plans[0]["valid"] and not plans[0]["rejected_for"]
            assert any(
                c["kind"] == "move" and c["new_start"].endswith("16:30:00-08:00")
                for c in plans[0]["changes"]
            )
            assert any(c.get("to_person_id") == "william" for c in plans[0]["changes"])
            for plan in plans:
                assert admitted["person_id"] not in plan["affected_people"]
                assert all(c.get("to_person_id") != admitted["person_id"] for c in plan["changes"])
                ids = [c["commitment_id"] for c in plan["changes"]]
                owners = await household.read(
                    "MATCH (c:Commitment) WHERE c.id IN $ids RETURN c.owner_id AS owner",
                    {"ids": ids},
                )
                assert all(row["owner"] != admitted["person_id"] for row in owners)
            client.headers["Authorization"] = "Bearer " + admitted["token"]
            plan_id = plans[0]["plan_id"]
            query = "MATCH (p:Plan {id: $id}) OPTIONAL MATCH (p)-[:APPROVED_BY]->(a:Approval) RETURN coalesce(p.applied,false) AS applied, count(a) AS n"
            params = {"id": plan_id}
            unchanged = await household.read(query, params)
            response = await client.post(
                f"/plans/{plan_id}/approve",
                json={"person_id": admitted["person_id"], "decision": "approve"},
            )
            assert response.status_code == 422
            assert (await client.post(f"/plans/{plan_id}/apply")).status_code == 403
            assert await household.read(query, params) == unchanged

    asyncio.run(scenario())


def test_guests_cannot_edit_places_but_members_keep_access(tmp_path):
    async def scenario():
        async with running(tmp_path, demo_guests=True) as (app, client):
            admin = dict(client.headers)
            admitted = await guest(client)
            client.headers["Authorization"] = "Bearer " + admitted["token"]
            before = (await client.get("/household/places")).json()
            assert (
                await client.post("/household/places", json={"name": "Guest place"})
            ).status_code == 403
            assert (
                await client.patch("/household/places/home", json={"name": "Renamed"})
            ).status_code == 403
            assert (await client.get("/household/places")).json() == before
            client.headers.update(admin)
            assert (
                await client.post("/household/places", json={"name": "Library"})
            ).status_code == 201
            assert (
                await client.patch("/household/places/library", json={"name": "Local library"})
            ).status_code == 200
            await use_member(app, client, "emma")
            assert (
                await client.post(
                    "/household/places", json={"name": "Emma place", "owner_id": "emma"}
                )
            ).status_code == 201
            assert (
                await client.patch("/household/places/emma-place", json={"name": "Emma office"})
            ).status_code == 200

    asyncio.run(scenario())


def test_guest_run_quota_shared_without_double_charging_chat(tmp_path, monkeypatch):
    from backend.app.api import routes

    monkeypatch.setattr(routes, "GUEST_RUNS_PER_HOUR", 3, raising=False)

    async def scenario():
        async with running(tmp_path, demo_guests=True) as (app, client):
            admin = dict(client.headers)
            admitted = await guest(client)
            client.headers["Authorization"] = "Bearer " + admitted["token"]
            text = "Sarah's weekly sync is running till 18:30"
            for path, said in (("/runs", text), ("/chat", "@wegotchu " + text), ("/runs", text)):
                response = await client.post(path, json={"text": said})
                assert response.status_code in (200, 202), response.text
                await client.get(f"/runs/{response.json()['run_id']}/stream")
            before = await app.state.wegotchu.household.read("MATCH (r:Run) RETURN count(r) AS n")
            for path, body in (
                ("/chat", {"text": "hi wegotchu"}),
                ("/runs", {"text": text}),
                ("/runs/unknown/overrule", {"message_id": "unknown"}),
            ):
                response = await client.post(path, json=body)
                assert response.status_code == 429 and "retry-after" in response.headers
                assert (
                    await app.state.wegotchu.household.read("MATCH (r:Run) RETURN count(r) AS n")
                    == before
                )
            client.headers.update(admin)
            assert (await client.post("/chat", json={"text": "hi"})).status_code == 200

    asyncio.run(scenario())


def test_guest_expiry_preserves_people_and_releases_guest_capacity(tmp_path, monkeypatch):
    from backend.app.api import onboarding_routes

    monkeypatch.setattr(onboarding_routes, "GUEST_CALLS_PER_WINDOW", 30)

    async def scenario():
        async with running(tmp_path, demo_guests=True) as (app, client):
            now = datetime(2026, 12, 16, 12, tzinfo=UTC)
            app.state.wegotchu.auth.now = lambda: now
            app.state.wegotchu.onboarding.now = lambda: now
            visitors = [await guest(client, f"Visitor {i}") for i in range(20)]
            headers = {"Authorization": "Bearer " + visitors[0]["token"]}
            assert (await client.get("/me", headers=headers)).status_code == 200
            assert (await app.state.wegotchu.auth.authenticate(visitors[0]["token"])).guest is True
            assert (await client.post("/demo/guest", json={"name": "Full"})).status_code == 409
            now += timedelta(hours=25)
            assert (await client.get("/me", headers=headers)).status_code == 401
            rows = await app.state.wegotchu.household.read(
                "MATCH (p:Person {id: $id}) RETURN p.id AS id", {"id": visitors[0]["person_id"]}
            )
            assert rows == [{"id": visitors[0]["person_id"]}]
            assert (
                await client.post("/demo/guest", json={"name": "New visitor"})
            ).status_code == 200

    asyncio.run(scenario())


def test_guest_names_are_unique_before_any_identity_write(tmp_path):
    async def scenario():
        async with running(tmp_path, demo_guests=True) as (app, client):
            before = await identity_counts(app)
            for name in ("Sarah", "SARAH ", "sarah"):
                response = await client.post("/demo/guest", json={"name": name})
                assert (
                    response.status_code == 409
                    and response.json()["detail"] == "that name is taken"
                )
                assert await identity_counts(app) == before
            await guest(client, "New Visitor")
            before = await identity_counts(app)
            response = await client.post("/demo/guest", json={"name": " NEW   visitor "})
            assert response.status_code == 409 and response.json()["detail"] == "that name is taken"
            assert await identity_counts(app) == before

    asyncio.run(scenario())


def test_person_and_place_edits_require_idle_and_decision_lock(tmp_path):
    async def scenario():
        async with running(tmp_path) as (app, client):
            state = app.state.wegotchu
            places = (await client.get("/household/places")).json()
            before = await state.household.read(
                "MATCH (p:Person {id:'emma'}) RETURN p.role AS role, p.can_drive AS can_drive"
            )
            state.runs["x"] = RunRecord("x")
            for method, path, body in (
                ("PATCH", "/household/people/emma", {"role": "aunt"}),
                ("POST", "/household/places", {"name": "Library"}),
                ("PATCH", "/household/places/home", {"name": "New home"}),
            ):
                assert (await client.request(method, path, json=body)).status_code == 409
            assert (
                await state.household.read(
                    "MATCH (p:Person {id:'emma'}) RETURN p.role AS role, p.can_drive AS can_drive"
                )
                == before
            )
            assert (await client.get("/household/places")).json() == places
            admin = dict(client.headers)
            await use_member(app, client, "emma")
            assert (
                await client.patch("/household/people/ghost", json={"role": "x"})
            ).status_code == 403
            assert (
                await client.patch("/household/places/ghost", json={"name": "x"})
            ).status_code == 404
            assert (
                await client.patch("/household/places/home", json={"name": "x"})
            ).status_code == 403
            assert (
                await client.post("/household/places", json={"name": "Office", "owner_id": "sarah"})
            ).status_code == 403
            client.headers.update(admin)
            state.runs["x"].finished = True
            await app.state.plan_decision_lock.acquire()
            task = asyncio.create_task(
                client.patch("/household/people/emma", json={"role": "aunt"})
            )
            try:
                with pytest.raises(TimeoutError):
                    await asyncio.wait_for(asyncio.shield(task), 0.2)
            finally:
                app.state.plan_decision_lock.release()
                response = await task
            assert response.status_code == 200
            assert (
                await client.post("/household/places", json={"name": "Library"})
            ).status_code == 201
            assert (
                await client.patch("/household/places/home", json={"name": "New home"})
            ).status_code == 200

    asyncio.run(scenario())


def test_live_coordinator_tool_refuses_guest_assignment(tmp_path):
    from backend.app.agents.tools import CoordinatorTools
    from backend.app.llm.client import CallLog
    from backend.app.llm.mock import MockLLM

    async def scenario():
        async with running(tmp_path, demo_guests=True) as (app, client):
            admitted = await guest(client)
            state = app.state.wegotchu
            tools = CoordinatorTools(
                state.household,
                {},
                {},
                state.embedder,
                MockLLM(CallLog(10)),
                state.onboarding.household_day(),
                "guest-tool-run",
            )
            await tools.match_disruption("Sarah's weekly sync runs till 18:30")
            changes = [
                {
                    "kind": "reassign",
                    "commitment_id": "sophie-pickup@wegotchu|2026-12-15",
                    "to_person_id": admitted["person_id"],
                }
            ]
            before = await state.household.read("MATCH (p:Plan) RETURN count(p) AS n")
            with pytest.raises(ValueError, match="guests cannot be assigned work"):
                await tools.propose_plan(changes, "x")
            assert await state.household.read("MATCH (p:Plan) RETURN count(p) AS n") == before
            assert tools.plans == []
            result = await tools.execute("propose_plan", {"changes": changes, "rationale": "x"})
            assert result["ok"] is False and "guests cannot be assigned work" in result["error"]
            changes[0]["to_person_id"] = "william"
            result = await tools.propose_plan(changes, "x")
            assert result["plan"]["plan_id"]
            assert result["plan"]["changes"][0]["to_person_id"] == "william"

    asyncio.run(scenario())


def test_guest_cannot_convert_imported_places(tmp_path):
    async def scenario():
        async with running(tmp_path, demo_guests=True, imports_dir=tmp_path / "imports") as (
            _app,
            client,
        ):
            admitted = await guest(client)
            client.headers["Authorization"] = "Bearer " + admitted["token"]
            calendar = b"BEGIN:VCALENDAR\r\nVERSION:2.0\r\nBEGIN:VEVENT\r\nUID:guest-place\r\nDTSTART:20261215T090000Z\r\nDTEND:20261215T100000Z\r\nSUMMARY:Visit\r\nLOCATION:Guest depot\r\nEND:VEVENT\r\nEND:VCALENDAR\r\n"
            imported = await client.post(
                "/household/import-ics",
                data={"person_id": admitted["person_id"]},
                files={"file": ("guest.ics", calendar, "text/calendar")},
            )
            assert imported.status_code == 200
            before = (await client.get("/household/places")).json()
            response = await client.post(
                "/household/places/from-import",
                json={"name": "Guest depot", "travel": [{"to_id": "home", "minutes": 10}]},
            )
            assert response.status_code == 403
            assert (await client.get("/household/places")).json() == before

    asyncio.run(scenario())
