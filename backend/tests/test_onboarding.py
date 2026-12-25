import asyncio
import hashlib
import json
from contextlib import asynccontextmanager
from datetime import datetime, time
from zoneinfo import ZoneInfo

import httpx
import pytest
from backend.app.config import Settings
from backend.app.graph.actor import StoreActor
from backend.app.main import create_app
from backend.app.onboarding import Onboarding, OnboardingError
from backend.tests.test_api import parse_sse, running, use_member
from backend.tests.test_e2e import run_to_done
from icalendar import Calendar, Event

# Somewhere it is still morning, so that a plan for later today is never already too late.
ZONE = next(
    zone
    for zone in ("America/Los_Angeles", "Europe/London", "Asia/Tokyo")
    if datetime.now(ZoneInfo(zone)).hour < 12
)


def test_person_patch_scope_precedes_lookup(tmp_path):
    async def scenario():
        async with running(tmp_path) as (app, client):
            admin_headers = dict(client.headers)
            await use_member(app, client, "emma")
            assert (
                await client.patch("/household/people/ghost", json={"role": "aunt"})
            ).status_code == 403
            own = await client.patch("/household/people/emma", json={"role": "aunt"})
            assert own.status_code == 200 and own.json()["role"] == "aunt"
            client.headers.update(admin_headers)
            assert (
                await client.patch("/household/people/ghost", json={"role": "aunt"})
            ).status_code == 404

    asyncio.run(scenario())


def test_public_setup_status_omits_household_name(tmp_path):
    async def scenario():
        async with running(tmp_path) as (_app, client):
            client.headers.pop("Authorization")
            response = await client.get("/setup/status")
            assert response.status_code == 200
            assert "household_name" not in response.json()

    asyncio.run(scenario())


@asynccontextmanager
async def empty_app(tmp_path, **kwargs):
    settings = Settings(
        _env_file=None,
        data_dir=tmp_path / "data",
        imports_dir=tmp_path / "imports",
        embeddings="mock",
        llm_provider="mock",
        start_empty=True,
        **kwargs,
    )
    app = create_app(settings)
    async with (
        app.router.lifespan_context(app),
        httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as client,
    ):
        yield app, client


async def setup_family(app, client, name="Alice"):
    code = await app.state.wegotchu.onboarding.issue_setup_code()
    response = await client.post(
        "/setup",
        json={
            "setup_code": code,
            "household_name": "Our household",
            "timezone": ZONE,
            "you": {"name": name, "role": "parent", "can_drive": True},
        },
    )
    assert response.status_code == 200, response.text
    body = response.json()
    client.headers["Authorization"] = "Bearer " + body["token"]
    return body, code


async def add_adult(client, name="Blake", **kwargs):
    response = await client.post(
        "/household/people",
        json={
            "name": name,
            "role": "parent",
            "can_drive": True,
            "has_agent": True,
            **kwargs,
        },
    )
    assert response.status_code == 201, response.text
    return response.json()


async def join_invite(client, code):
    response = await client.post("/auth/join", json={"code": code})
    assert response.status_code == 200, response.text
    return response.json()["token"]


def calendar_bytes(day, entries):
    calendar = Calendar()
    calendar.add("VERSION", "2.0")
    calendar.add("PRODID", "-//wegotchu onboarding test//EN")
    for uid, title, begin, end, location in entries:
        event = Event()
        event.add("UID", uid)
        event.add("SUMMARY", title)
        event.add("DTSTART", datetime.combine(day, time.fromisoformat(begin), ZoneInfo(ZONE)))
        event.add("DTEND", datetime.combine(day, time.fromisoformat(end), ZoneInfo(ZONE)))
        event.add("LOCATION", location)
        calendar.add_component(event)
    return calendar.to_ical()


async def import_calendar(client, person, data):
    response = await client.post(
        "/household/import-ics",
        data={"person_id": person},
        files={"file": ("calendar.ics", data, "text/calendar")},
    )
    assert response.status_code == 200, response.text
    return response.json()


async def confirm_builder(client, person):
    response = await client.post(f"/builder/propose/{person}")
    assert response.status_code == 200, response.text
    proposals = response.json()["proposals"]
    assert proposals
    response = await client.post(
        "/builder/confirm",
        json={
            "person_id": person,
            "proposal_ids": [p["id"] for p in proposals],
        },
    )
    assert response.status_code == 200, response.text


def test_setup_single_use_hash_and_status(tmp_path):
    async def scenario():
        async with empty_app(tmp_path) as (app, client):
            before = (await client.get("/setup/status")).json()
            assert {k: v for k, v in before.items() if k != "provider_key_notice"} == {
                "state": "empty"
            }
            code = await app.state.wegotchu.onboarding.issue_setup_code()
            body = {
                "setup_code": "wrong",
                "household_name": "First family",
                "timezone": ZONE,
                "you": {"name": "Alice", "role": "parent", "can_drive": True},
            }
            assert (await client.post("/setup", json=body)).status_code == 401
            body["setup_code"] = code
            response = await client.post("/setup", json=body)
            assert response.status_code == 200 and response.json()["admin"] is True
            after = (await client.get("/setup/status")).json()
            assert {k: v for k, v in after.items() if k != "provider_key_notice"} == {
                "state": "ready"
            }
            assert (await app.state.wegotchu.onboarding.status())[
                "household_name"
            ] == "First family"
            client.headers["Authorization"] = "Bearer " + response.json()["token"]
            checklist = (await client.get("/household/checklist")).json()
            (tmp_path / "setup-evidence.json").write_text(
                json.dumps(
                    {
                        "before": before,
                        "after": after,
                        "checklist": checklist,
                    }
                ),
                encoding="utf-8",
            )
            # The same used auth credential also fails with an independently empty household.
            household = StoreActor(tmp_path / "fresh-household")
            try:
                await household.start()
                state = app.state.wegotchu
                fresh = Onboarding(
                    household,
                    state.auth,
                    state.onboarding.registry,
                    state.onboarding.keys,
                    tmp_path / "fresh-data",
                )
                with pytest.raises(OnboardingError) as error:
                    await fresh.setup(code, "Another family", ZONE, body["you"])
                assert error.value.status == 401
            finally:
                await household.close()
            body["setup_code"] = await app.state.wegotchu.onboarding.issue_setup_code()
            assert (await client.post("/setup", json=body)).status_code == 409
        snapshot = (tmp_path / "data/auth/graph.json").read_text(encoding="utf-8")
        assert hashlib.sha256(code.encode()).hexdigest() in snapshot
        assert code not in snapshot

    asyncio.run(scenario())


def test_member_person_permissions_and_patch_shape(tmp_path):
    async def scenario():
        async with empty_app(tmp_path) as (app, client):
            admin, _ = await setup_family(app, client)
            member = await add_adult(client)
            token = await join_invite(client, member["invite_code"])
            client.headers["Authorization"] = "Bearer " + token
            assert (
                await client.post("/household/people", json={"name": "Other"})
            ).status_code == 403
            assert (
                await client.patch(
                    f"/household/people/{admin['person_id']}", json={"name": "Changed"}
                )
            ).status_code == 403
            response = await client.patch("/household/people/blake", json={"name": "Blake B"})
            assert response.status_code == 200 and response.json()["name"] == "Blake B"
            assert (
                await client.patch("/household/people/blake", json={"has_agent": False})
            ).status_code == 422

    asyncio.run(scenario())


def test_dependent_care_edges_and_slug_collisions(tmp_path):
    async def scenario():
        async with empty_app(tmp_path) as (app, client):
            admin, _ = await setup_family(app, client)
            response = await client.post(
                "/household/people",
                json={
                    "name": "Casey",
                    "is_dependent": True,
                    "has_agent": True,
                    "cared_for_by": [admin["person_id"]],
                },
            )
            assert response.status_code == 201
            child = response.json()
            assert child["invite_code"] is None and child["person"]["has_agent"] is False
            assert not (tmp_path / "data/private/casey").exists()
            assert not (tmp_path / "data/keys/casey.key").exists()
            places = (await client.get("/household/places")).json()["places"]
            assert not any(p["owner_id"] == "casey" for p in places)
            assert (
                await client.post(
                    "/household/people",
                    json={
                        "name": "Invalid",
                        "is_dependent": True,
                        "has_work": True,
                    },
                )
            ).status_code == 422
            assert (
                await client.post(
                    "/household/people",
                    json={
                        "name": "Unknown",
                        "cares_for": ["missing"],
                    },
                )
            ).status_code == 422
            first = await add_adult(client, "Sam", cares_for=["casey"])
            second = await add_adult(client, "Sam")
            assert first["person"]["id"] == "sam" and second["person"]["id"] == "sam-2"
            edges = await app.state.wegotchu.household.read(
                "MATCH (a:Person)-[:CARES_FOR]->(b:Person) RETURN a.id AS a, b.id AS b"
            )
            assert {("alice", "casey"), ("sam", "casey")} <= {(r["a"], r["b"]) for r in edges}
            # Orphaned keys are not reused for a new person of the same name.
            app.state.wegotchu.onboarding.keys.ensure_key("jordan")
            orphan = await add_adult(client, "Jordan")
            assert orphan["person"]["id"] == "jordan-2"

    asyncio.run(scenario())


def test_work_places_for_adults_but_not_guests(tmp_path):
    async def scenario():
        async with empty_app(tmp_path, demo_guests=True) as (app, client):
            await setup_family(app, client)
            await add_adult(client)
            response = await client.post("/demo/guest", json={"name": "Judge"})
            assert response.status_code == 200
            places = (await client.get("/household/places")).json()["places"]
            assert {p["id"]: (p["name"], p["owner_id"]) for p in places} == {
                "alice-work": ("Alice's work", "alice"),
                "blake-work": ("Blake's work", "blake"),
            }
            assert not any(p["owner_id"] == response.json()["person_id"] for p in places)

    asyncio.run(scenario())


def test_import_own_office_rename_and_shared_suggestions(tmp_path):
    async def scenario():
        async with empty_app(tmp_path) as (app, client):
            admin, _ = await setup_family(app, client, "Sarah")
            second = await add_adult(client, "William")
            william_token = await join_invite(client, second["invite_code"])
            day = datetime.now(ZoneInfo(ZONE)).date()
            for person, token in (("sarah", admin["token"]), ("william", william_token)):
                client.headers["Authorization"] = "Bearer " + token
                await import_calendar(
                    client,
                    person,
                    calendar_bytes(
                        day,
                        [
                            (person + "-meeting@test", "Meeting", "09:00", "10:00", "Office"),
                        ],
                    ),
                )
            rows = await app.state.wegotchu.household.read(
                "MATCH (c:Commitment)-[:AT]->(l:Location) RETURN c.owner_id AS owner, l.id AS place"
            )
            assert {(r["owner"], r["place"]) for r in rows} == {
                ("sarah", "sarah-work"),
                ("william", "william-work"),
            }
            assert (
                await client.patch("/household/places/sarah-work", json={"name": "Wrong"})
            ).status_code == 403
            assert (
                await client.patch("/household/places/william-work", json={"name": "Studio"})
            ).status_code == 200
            client.headers["Authorization"] = "Bearer " + admin["token"]
            assert (
                await client.patch("/household/places/william-work", json={"name": "Studio B"})
            ).status_code == 200
            expected = {"Home", "School", "Clinic", "Grocery", "Gym"}
            assert {
                p["name"]
                for p in (await client.get("/household/places/suggestions")).json()["suggestions"]
            } == expected
            for name in sorted(expected):
                assert (
                    await client.post("/household/places", json={"name": name})
                ).status_code == 201
            assert (await client.get("/household/places/suggestions")).json() == {"suggestions": []}
            assert (
                await client.post("/household/places", json={"name": "HOME"})
            ).status_code == 409

    asyncio.run(scenario())


def test_new_adult_private_note_sealed_on_disk(tmp_path):
    async def scenario():
        async with empty_app(tmp_path) as (app, client):
            await setup_family(app, client)
            adult = await add_adult(client)
            token = await join_invite(client, adult["invite_code"])
            client.headers["Authorization"] = "Bearer " + token
            note = "I need a quiet break before the evening school run."
            response = await client.post("/me/notes", json={"kind": "preference", "text": note})
            assert response.status_code == 201 and response.json()["text"] == note
            assert "blake" in app.state.wegotchu.private
            assert (await client.get("/me/notes")).json()["notes"][0]["text"] == note
        snapshot = (tmp_path / "data/private/blake/graph.json").read_text(encoding="utf-8")
        assert "wgs1:" in snapshot and note not in snapshot

    asyncio.run(scenario())


def test_travel_bidirectional_validation_and_upsert(tmp_path):
    async def scenario():
        async with empty_app(tmp_path) as (app, client):
            await setup_family(app, client)
            await client.post("/household/places", json={"name": "Home"})
            for minutes in (0, 601):
                assert (
                    await client.put(
                        "/household/travel",
                        json={"from_id": "home", "to_id": "alice-work", "minutes": minutes},
                    )
                ).status_code == 422
            assert (
                await client.put(
                    "/household/travel", json={"from_id": "home", "to_id": "home", "minutes": 10}
                )
            ).status_code == 422
            assert (
                await client.put(
                    "/household/travel", json={"from_id": "home", "to_id": "missing", "minutes": 10}
                )
            ).status_code == 404
            for minutes in (20, 25):
                response = await client.put(
                    "/household/travel",
                    json={"from_id": "home", "to_id": "alice-work", "minutes": minutes},
                )
                assert response.status_code == 200
            rows = await app.state.wegotchu.household.read(
                "MATCH (a:Location)-[t:TRAVEL]->(b:Location) RETURN a.id AS a, b.id AS b, t.minutes AS minutes"
            )
            assert sorted((r["a"], r["b"], r["minutes"]) for r in rows) == [
                ("alice-work", "home", 25),
                ("home", "alice-work", 25),
            ]
            assert len((await client.get("/household/places")).json()["travel"]) == 1

    asyncio.run(scenario())


def test_runtime_added_agent_is_asked(tmp_path):
    async def scenario():
        async with running(tmp_path, imports_dir=tmp_path / "imports") as (app, client):
            adult = await add_adult(client, "Taylor", has_work=False)
            assert adult["person"]["id"] in app.state.wegotchu.private
            run_id, events = await run_to_done(client)
            assert events[-1][1]["status"] == "ok"
            run = (await client.get(f"/runs/{run_id}")).json()
            assert any(
                m["to_agent"] == "taylor" and m["kind"] == "request" for m in run["messages"]
            )

    asyncio.run(scenario())


def test_notes_scope_coordinator_prompts_and_public_query(tmp_path, monkeypatch):
    from backend.app.api import routes

    async def scenario():
        logs = []
        original = routes.get_llm

        def recorded(settings, log):
            logs.append(log)
            return original(settings, log)

        monkeypatch.setattr(routes, "get_llm", recorded)
        async with running(tmp_path, imports_dir=tmp_path / "imports") as (app, client):
            note = "I keep a confidential knitting diary in a violet cupboard."
            response = await client.post("/me/notes", json={"kind": "limit", "text": note})
            assert response.status_code == 201
            await use_member(app, client, "ellie")
            assert note not in (await client.get("/me/notes")).text
            run_id, events = await run_to_done(client)
            assert events[-1][1]["status"] == "ok"
            assert run_id
            prompts = [
                record.user
                for log in logs
                for record in log.records
                if record.agent == "coordinator"
            ]
            assert prompts and all(note not in prompt for prompt in prompts)
            response = await client.post(
                "/query",
                json={
                    "cypher": "MATCH (n) RETURN n.text AS text, n.private_text AS private_text LIMIT 50"
                },
            )
            assert response.status_code == 200 and note not in response.text

    asyncio.run(scenario())


def test_guest_flag_token_and_rate_limit(tmp_path):
    async def scenario():
        async with empty_app(tmp_path / "disabled") as (_, client):
            assert (await client.post("/demo/guest", json={"name": "Judge"})).status_code == 404
        async with empty_app(tmp_path / "enabled", demo_guests=True) as (_, client):
            for n in range(5):
                response = await client.post("/demo/guest", json={"name": "Judge " + str(n)})
                assert response.status_code == 200
                client.headers["Authorization"] = "Bearer " + response.json()["token"]
                me = await client.get("/me")
                assert me.status_code == 200 and me.json()["admin"] is False
            assert (await client.post("/demo/guest", json={"name": "Sixth"})).status_code == 429

    asyncio.run(scenario())


def test_checklist_join_import_builder_and_place_travel(tmp_path):
    async def scenario():
        async with empty_app(tmp_path) as (app, client):
            admin, _ = await setup_family(app, client)
            adult = await add_adult(client)

            async def person():
                people = (await client.get("/household/checklist")).json()["people"]
                return next(p for p in people if p["person_id"] == "blake")

            assert await person() == {
                "person_id": "blake",
                "name": "Blake",
                "role": "parent",
                "can_drive": True,
                "has_agent": True,
                "is_dependent": False,
                "joined": False,
                "admin": False,
                "has_calendar": False,
                "builder_confirmed": False,
            }
            token = await join_invite(client, adult["invite_code"])
            client.headers["Authorization"] = "Bearer " + token
            assert (await person())["joined"] is True
            day = datetime.now(ZoneInfo(ZONE)).date()
            await import_calendar(
                client,
                "blake",
                calendar_bytes(
                    day,
                    [
                        ("blake-meeting@test", "Morning meeting", "09:00", "10:00", "Office"),
                    ],
                ),
            )
            assert (await person())["has_calendar"] is True
            assert (await person())["builder_confirmed"] is False
            await confirm_builder(client, "blake")
            assert (await person())["builder_confirmed"] is True
            client.headers["Authorization"] = "Bearer " + admin["token"]
            await client.post("/household/places", json={"name": "Home"})
            before = (await client.get("/household/checklist")).json()
            assert "home" in {p["id"] for p in before["places_without_travel"]}
            await client.put(
                "/household/travel", json={"from_id": "home", "to_id": "alice-work", "minutes": 15}
            )
            after = (await client.get("/household/checklist")).json()
            assert "home" not in {p["id"] for p in after["places_without_travel"]}

    asyncio.run(scenario())


def test_empty_reset_revokes_old_token_and_reused_slug(tmp_path):
    async def scenario():
        async with empty_app(tmp_path, allow_reset=True) as (app, client):
            old, _ = await setup_family(app, client)
            reset = await client.post("/household/reset?empty=1")
            assert reset.status_code == 200 and "code" not in reset.text
            assert (await client.get("/setup/status")).json()["state"] == "empty"
            assert (await client.get("/me")).status_code == 401
            new, _ = await setup_family(app, client)
            assert new["token"] != old["token"]
            # Even if a migration later reuses an orphaned person's slug, its old
            # credential cannot become valid again. No filesystem cleanup is needed.
            assert new["person_id"] != old["person_id"]
            await app.state.wegotchu.household.write(
                "CREATE (:Person {id: $id, name: 'New occupant', has_agent: true, admin: false})",
                {"id": old["person_id"]},
            )
            client.headers["Authorization"] = "Bearer " + old["token"]
            assert (await client.get("/me")).status_code == 401
            assert not app.state.wegotchu.pending.as_dict()

    asyncio.run(scenario())


def test_real_household_mock_loop_changes_covering_calendar(tmp_path):
    async def scenario():
        async with empty_app(tmp_path) as (app, client):
            admin, _ = await setup_family(app, client)
            adult = await add_adult(client)
            token = await join_invite(client, adult["invite_code"])
            child = await client.post(
                "/household/people",
                json={
                    "name": "Casey",
                    "is_dependent": True,
                    "cared_for_by": ["alice", "blake"],
                },
            )
            assert child.status_code == 201
            for place in ("Home", "School"):
                assert (
                    await client.post("/household/places", json={"name": place})
                ).status_code == 201
            places = (await client.get("/household/places")).json()["places"]
            ids = [p["id"] for p in places]
            for index, source in enumerate(ids):
                for target in ids[index + 1 :]:
                    response = await client.put(
                        "/household/travel",
                        json={"from_id": source, "to_id": target, "minutes": 10},
                    )
                    assert response.status_code == 200
            # Compute today's date independently, rather than copying the app's day result.
            day = datetime.now(ZoneInfo(ZONE)).date()
            assert app.state.wegotchu.onboarding.household_day() == day
            await import_calendar(
                client,
                "alice",
                calendar_bytes(
                    day,
                    [
                        ("alice-meeting@test", "Weekly meeting", "15:00", "17:00", "Office"),
                        ("casey-pickup@test", "Casey school pickup", "17:30", "17:45", "School"),
                    ],
                ),
            )
            await confirm_builder(client, "alice")
            client.headers["Authorization"] = "Bearer " + token
            await import_calendar(
                client,
                "blake",
                calendar_bytes(
                    day,
                    [
                        ("blake-breakfast@test", "Breakfast", "08:00", "08:30", "Home"),
                    ],
                ),
            )
            await confirm_builder(client, "blake")
            before = (await client.get("/export/blake.ics")).content
            client.headers["Authorization"] = "Bearer " + admin["token"]
            response = await client.post(
                "/runs",
                json={"text": "Alice's weekly meeting is running till 18:30", "mode": "graph"},
            )
            assert response.status_code == 202
            run_id = response.json()["run_id"]
            events = parse_sse((await client.get(f"/runs/{run_id}/stream")).text)
            assert events[-1][1]["status"] == "ok", events
            run = (await client.get(f"/runs/{run_id}")).json()
            applicable = [p for p in run["plans"] if p["valid"] and not p["rejected_for"]]
            assert applicable, run
            plan = applicable[0]
            assert any(
                c["kind"] == "reassign" and c["to_person_id"] == "blake" for c in plan["changes"]
            )
            tokens = {"alice": admin["token"], "blake": token}
            for person in plan["affected_people"]:
                client.headers["Authorization"] = "Bearer " + tokens[person]
                approval = await client.post(
                    f"/plans/{plan['plan_id']}/approve",
                    json={"person_id": person, "decision": "approve"},
                )
                assert approval.status_code == 200, approval.text
            applied = await client.post(f"/plans/{plan['plan_id']}/apply")
            assert applied.status_code == 200, applied.text
            client.headers["Authorization"] = "Bearer " + token
            after = (await client.get("/export/blake.ics")).content
            assert before != after
            titles = {str(e["SUMMARY"]) for e in Calendar.from_ical(after).walk("VEVENT")}
            assert "Casey school pickup" in titles

    asyncio.run(scenario())


def test_setup_code_cli_uses_configured_store_and_refuses_writer(tmp_path):
    import os
    import subprocess
    import sys
    from pathlib import Path

    root = Path(__file__).resolve().parents[2]
    data = tmp_path / "configured-data"
    # Configure only the child process; the parent and system environment stay intact.
    child_env = {**os.environ, "DATA_DIR": str(data), "PUBLIC_APP_URL": "http://localhost:5173"}
    command = [sys.executable, str(root / "tasks.py"), "setup-code"]
    result = subprocess.run(
        command, cwd=root, env=child_env, capture_output=True, text=True, timeout=15, check=False
    )
    assert result.returncode == 0, result.stderr
    link = result.stdout.strip().removeprefix("wegotchu setup link: ")
    assert link.startswith("http://localhost:5173/app/start#setup=wgs_")
    code = link.partition("#setup=")[2]
    snapshot = (data / "auth/graph.json").read_text(encoding="utf-8")
    assert code not in snapshot and hashlib.sha256(code.encode()).hexdigest() in snapshot

    async def locked():
        actor = StoreActor(data / "auth")
        try:
            await actor.start()
            refusal = await asyncio.to_thread(
                subprocess.run,
                command,
                cwd=root,
                env=child_env,
                capture_output=True,
                text=True,
                timeout=15,
            )
            assert refusal.returncode == 1
            assert "stop the server first" in refusal.stderr
        finally:
            await actor.close()

    asyncio.run(locked())


def test_me_carries_the_household_name_the_family_chose(tmp_path):
    async def scenario():
        async with empty_app(tmp_path) as (app, client):
            code = await app.state.wegotchu.onboarding.issue_setup_code()
            response = await client.post(
                "/setup",
                json={
                    "setup_code": code,
                    "household_name": "The Okafor-Lindqvists",
                    "timezone": ZONE,
                    "you": {"name": "Priya", "role": "parent", "can_drive": True},
                },
            )
            client.headers["Authorization"] = "Bearer " + response.json()["token"]
            me = (await client.get("/me")).json()
            assert me["household_name"] == "The Okafor-Lindqvists"
            assert me["name"] == "Priya" and me["admin"] is True

    asyncio.run(scenario())
