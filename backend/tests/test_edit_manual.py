import asyncio
from datetime import timedelta

from backend.app.api.deps import RunRecord
from backend.tests.test_api import running, use_member

TITLE = "Kofi's swim practice"
NEW_TITLE = "Kofi's pool lesson"


def spec_for(day, **extra):
    return {
        "title": TITLE,
        "start": f"{day}T16:00:00",
        "end": f"{day}T17:00:00",
        "visibility": "shared",
        **extra,
    }


async def create(client, day, **extra):
    response = await client.post("/me/commitments", json=spec_for(day, **extra))
    assert response.status_code == 201, response.text
    return response.json()["commitments"][0]


async def stored(state, commitment_id):
    rows = await state.household.read(
        "MATCH (c:Commitment {id: $id}) RETURN c.title AS title, c.title_sealed AS sealed, "
        "c.version AS version, c.emb AS emb, c.visibility AS visibility, toString(c.start) AS start",
        {"id": commitment_id},
    )
    return rows[0]


def test_owner_edit_changes_fields_bumps_version_and_embedding(tmp_path):
    async def scenario():
        async with running(tmp_path) as (app, client):
            state = app.state.wegotchu
            day = state.onboarding.household_day()
            row = await create(client, day, place_id="school", for_person_id="sophie")
            before = await stored(state, row["id"])
            moved = day + timedelta(days=2)
            body = {
                "title": NEW_TITLE,
                "start": f"{moved}T10:30:00",
                "end": f"{moved}T11:15:00",
                "visibility": "shared",
            }
            response = await client.put(f"/me/commitments/{row['id']}", json=body)
            assert response.status_code == 200, response.text
            edited = response.json()
            assert edited["id"] == row["id"] and edited["title"] == NEW_TITLE
            assert edited["start"].startswith(f"{moved}T10:30")
            assert edited["end"].startswith(f"{moved}T11:15")
            assert edited["place_id"] == "school" and edited["for_person_id"] == "sophie"
            assert edited["source"] == "manual" and edited["visibility"] == "shared"
            after = await stored(state, row["id"])
            assert after["version"] == before["version"] + 1
            assert after["emb"] != before["emb"]
            own = {r["id"]: r for r in (await client.get("/me/commitments")).json()["commitments"]}
            assert own[row["id"]]["title"] == NEW_TITLE
            assert own[row["id"]]["start"].startswith(f"{moved}T10:30")

    asyncio.run(scenario())


def test_edit_is_scoped_to_the_owner_and_to_manual_rows(tmp_path):
    async def scenario():
        async with running(tmp_path) as (app, client):
            state = app.state.wegotchu
            day = state.onboarding.household_day()
            row = await create(client, day)
            imported = next(
                r["id"] for r in await state.sources.list_own("sarah") if r["source"] == "ics"
            )
            body = {**spec_for(day), "title": NEW_TITLE}
            ics = await client.put(f"/me/commitments/{imported}", json=body)
            assert ics.status_code == 404 and ics.json() == {"detail": "unknown commitment"}
            await use_member(app, client, "ellie")
            unknown = await client.put("/me/commitments/unknown", json=body)
            denied = await client.put(f"/me/commitments/{row['id']}", json=body)
            assert denied.status_code == unknown.status_code == 404
            assert denied.json() == unknown.json()
            assert (await stored(state, row["id"]))["title"] == TITLE

    asyncio.run(scenario())


def test_edit_validation_and_run_guard(tmp_path):
    async def scenario():
        async with running(tmp_path) as (app, client):
            state = app.state.wegotchu
            day = state.onboarding.household_day()
            row = await create(client, day)
            url = f"/me/commitments/{row['id']}"
            far = day + timedelta(days=10)
            invalid = [
                {"end": f"{day}T15:00:00"},
                {"end": f"{day}T16:00:00"},
                {"start": f"{far}T10:00:00", "end": f"{far}T11:00:00"},
                {"title": "x" * 81},
                {"title": "  "},
                {"visibility": "secret"},
                {"end": f"{day + timedelta(days=1)}T17:00:00"},
            ]
            for change in invalid:
                response = await client.put(url, json={**spec_for(day), **change})
                assert response.status_code == 422, change
            assert (await stored(state, row["id"]))["version"] == 1
            state.runs["pending"] = RunRecord("pending")
            assert (await client.put(url, json=spec_for(day))).status_code == 409
            state.runs["pending"].finished = True
            assert (await client.put(url, json=spec_for(day))).status_code == 200

    asyncio.run(scenario())


def test_busy_only_edit_seals_the_title_and_back_again(tmp_path):
    async def scenario():
        async with running(tmp_path) as (app, client):
            state = app.state.wegotchu
            day = state.onboarding.household_day()
            row = await create(client, day)
            url = f"/me/commitments/{row['id']}"
            hidden = await client.put(
                url, json=spec_for(day, title=NEW_TITLE, visibility="busy_only")
            )
            assert hidden.status_code == 200 and hidden.json()["title"] == NEW_TITLE
            raw = await stored(state, row["id"])
            assert raw["title"] != NEW_TITLE and raw["sealed"].startswith("wgs1:")
            assert raw["visibility"] == "busy_only"
            owner = {
                r["id"]: r for r in (await client.get("/me/commitments")).json()["commitments"]
            }
            assert owner[row["id"]]["title"] == NEW_TITLE
            await use_member(app, client, "ellie")
            assert NEW_TITLE not in (await client.get("/household/graph")).text
            query = {"cypher": "MATCH (c:Commitment) RETURN c.title AS title LIMIT 50"}
            assert NEW_TITLE not in (await client.post("/query", json=query)).text
            await use_member(app, client, "sarah")
            shown = await client.put(url, json=spec_for(day, title=NEW_TITLE, visibility="shared"))
            assert shown.status_code == 200
            back = await stored(state, row["id"])
            assert back["sealed"] is None and back["title"] == NEW_TITLE
            assert back["version"] == 3

    asyncio.run(scenario())
