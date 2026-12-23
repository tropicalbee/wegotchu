import asyncio
import json
from datetime import datetime, timedelta
from pathlib import Path

import pytest
from backend.app.ingest.seed import load_seed
from backend.tests.test_afterdecline import decline, settle
from backend.tests.test_api import running, use_member
from backend.tests.test_decisions import Who, close_of, new_plan, set_clock
from backend.tests.test_e2e import approve_all, run_to_done
from backend.tests.test_provenance import GYM, seed_drop_plan


def test_notifier_delivery():
    from backend.app.notify import Notifier

    async def scenario():
        notifier = Notifier()
        async with notifier.subscribe("ellie") as ellie, notifier.subscribe("emma") as emma:
            event = {"kind": "approval_requested", "run_id": "r", "plan_id": "p"}
            async with notifier.subscribe("ellie") as second_tab:
                notifier.publish(["ellie"], event)
                assert await anext(ellie) == event
                assert await anext(second_tab) == event
            waiting = asyncio.create_task(anext(emma))
            await asyncio.sleep(0)
            assert not waiting.done()
            notifier.publish(None, event)
            assert await anext(ellie) == event
            assert await waiting == event
            for i in range(101):
                notifier.publish(
                    ["ellie"], {"kind": "run_started", "run_id": str(i), "plan_id": None}
                )
            assert (await anext(ellie))["run_id"] == "1"
        assert not notifier._subscribers

    asyncio.run(scenario())


def test_inbox_lifecycle(tmp_path):
    async def scenario():
        async with running(tmp_path) as (app, client):
            run_id, _ = await run_to_done(client)
            run = (await client.get(f"/runs/{run_id}")).json()
            plan = run["plans"][0]
            for person in ("william", "ellie"):
                await use_member(app, client, person)
                body = (await client.get("/me/inbox")).json()
                assert any(i["plan_id"] == plan["plan_id"] for i in body["items"])
                assert all(
                    i["plan_id"]
                    not in {
                        p["plan_id"] for p in run["plans"] if not p["valid"] or p["rejected_for"]
                    }
                    for i in body["items"]
                )
            for person in ("sarah", "emma"):
                await use_member(app, client, person)
                items = (await client.get("/me/inbox")).json()["items"]
                excluded = {
                    p["plan_id"] for p in run["plans"] if not p["valid"] or p["rejected_for"]
                }
                assert all(item["plan_id"] not in excluded for item in items)
            await use_member(app, client, "emma")
            assert all(
                i["plan_id"] != plan["plan_id"]
                for i in (await client.get("/me/inbox")).json()["items"]
            )
            await use_member(app, client, "ellie")
            await client.post(
                f"/plans/{plan['plan_id']}/approve",
                json={"person_id": "ellie", "decision": "approve"},
            )
            assert all(
                i["plan_id"] != plan["plan_id"]
                for i in (await client.get("/me/inbox")).json()["items"]
            )
            await use_member(app, client, "william")
            assert any(
                i["plan_id"] == plan["plan_id"]
                for i in (await client.get("/me/inbox")).json()["items"]
            )
            await approve_all(app, client, run_id)
            assert (await client.post(f"/plans/{plan['plan_id']}/apply")).status_code == 200
            for person in plan["affected_people"]:
                await use_member(app, client, person)
                assert any(
                    i["kind"] == "plan_applied" and i["plan_id"] == plan["plan_id"]
                    for i in (await client.get("/me/inbox")).json()["items"]
                )

    asyncio.run(scenario())


def test_routes_require_auth(tmp_path):
    async def scenario():
        async with running(tmp_path) as (_, client):
            client.headers.pop("Authorization")
            assert (await client.get("/me/inbox")).status_code == 401
            assert (await client.get("/me/events")).status_code == 401

    asyncio.run(scenario())


def test_stream_scoping(tmp_path):
    async def scenario():
        async with running(tmp_path) as (app, client):

            async def stream(person):
                await use_member(app, client, person)
                token = client.headers["Authorization"].encode()
                sent = asyncio.Queue()
                first = True

                async def receive():
                    nonlocal first
                    if first:
                        first = False
                        return {"type": "http.request", "body": b"", "more_body": False}
                    await asyncio.Event().wait()

                async def send(message):
                    await sent.put(message)

                scope = {
                    "type": "http",
                    "asgi": {"version": "3.0", "spec_version": "2.3"},
                    "http_version": "1.1",
                    "method": "GET",
                    "scheme": "http",
                    "path": "/me/events",
                    "raw_path": b"/me/events",
                    "query_string": b"",
                    "root_path": "",
                    "headers": [(b"authorization", token)],
                    "client": ("test", 1),
                    "server": ("test", 80),
                }
                task = asyncio.create_task(app(scope, receive, send))
                assert (await asyncio.wait_for(sent.get(), 3))["status"] == 200
                return sent, task

            ellie, ellie_task = await stream("ellie")
            emma, emma_task = await stream("emma")
            try:
                # Ensure both streaming generators have entered their contexts.
                while len(app.state.wegotchu.notifier._subscribers) < 2:
                    await asyncio.sleep(0)
                run_id, _ = await run_to_done(client)
                run = (await client.get(f"/runs/{run_id}")).json()
                plan_id = run["plans"][0]["plan_id"]

                async def read_event(queue):
                    message = await asyncio.wait_for(queue.get(), 3)
                    return json.loads(message["body"].decode().split("data: ", 1)[1].strip())

                assert (await read_event(ellie))["kind"] == "run_started"
                assert (await read_event(emma))["kind"] == "run_started"
                event = await read_event(ellie)
                assert event == {"kind": "approval_requested", "run_id": run_id, "plan_id": plan_id}
                assert all(
                    title not in json.dumps(event)
                    for title in ("Weekly sync", "Sophie school pickup", "Appointment")
                )
                update = {"kind": "run_updated", "run_id": run_id, "plan_id": None}
                assert await read_event(ellie) == update
                # Shared status hints carry ids only; unrelated approval requests
                # remain scoped to the affected members.
                unaffected_update = await read_event(emma)
                assert set(unaffected_update) == {"kind", "run_id", "plan_id"}
                assert unaffected_update == update
                assert emma.empty()
                keepalive = await asyncio.wait_for(emma.get(), 17)
                assert keepalive["body"] == b": keepalive\r\n\r\n"
            finally:
                ellie_task.cancel()
                emma_task.cancel()
                await asyncio.gather(ellie_task, emma_task, return_exceptions=True)
                assert not app.state.wegotchu.notifier._subscribers

    asyncio.run(scenario())


def test_inbox_age_and_limit(tmp_path):
    async def scenario():
        async with running(tmp_path) as (app, client):
            run_id, _ = await run_to_done(client)
            plan = (await client.get(f"/runs/{run_id}")).json()["plans"][0]
            await approve_all(app, client, run_id)
            assert (await client.post(f"/plans/{plan['plan_id']}/apply")).status_code == 200
            household = app.state.wegotchu.household
            await use_member(app, client, "ellie")
            await household.write(
                "MATCH (p:Plan {id: $id}) SET p.applied_at = datetime($ts)",
                {"id": plan["plan_id"], "ts": "2000-01-01T00:00:00+00:00"},
            )
            assert all(
                i["plan_id"] != plan["plan_id"]
                for i in (await client.get("/me/inbox")).json()["items"]
            )
            changes = await household.read(
                "MATCH (:Plan {id: $id})-[:HAS_CHANGE]->(c:Change) RETURN c.id AS id LIMIT 1",
                {"id": plan["plan_id"]},
            )
            await household.write(
                "MATCH (r:Run {id: $run}), (p:Plan {id: $id})-[:APPROVED_BY]->(a:Approval {person_id: 'ellie'}), (c:Change {id: $change}) "
                "UNWIND range(1, 25) AS n CREATE (r)-[:PROPOSED]->(q:Plan {id: 'copy-' + toString(n), applied: true, applied_at: datetime()})-[:APPROVED_BY]->(a) CREATE (q)-[:HAS_CHANGE]->(c)",
                {"run": run_id, "id": plan["plan_id"], "change": changes[0]["id"]},
            )
            items = (await client.get("/me/inbox")).json()["items"]
            assert len(items) == 20
            assert all(
                i["kind"] == "plan_applied" and i["plan_id"].startswith("copy-") for i in items
            )

    asyncio.run(scenario())


def test_notification_failure_does_not_fail_run_or_apply(tmp_path):
    async def scenario():
        async with running(tmp_path) as (app, client):

            def broken(*_args):
                raise RuntimeError("notification unavailable")

            app.state.wegotchu.notifier.publish = broken
            run_id, events = await run_to_done(client)
            assert events[-1][1]["status"] == "ok"
            plan = await approve_all(app, client, run_id)
            assert (await client.post(f"/plans/{plan['plan_id']}/apply")).status_code == 200

    asyncio.run(scenario())


# ---- S71: inbox text ----------------------------------------------------------------------

OLD_KEYS = {
    "approval_requested": {"kind", "run_id", "plan_id", "created_at", "closes_at"},
    "plan_applied": {"kind", "run_id", "plan_id", "applied_at"},
    "plan_declined": {"kind", "run_id", "plan_id", "person_id"},
}
TEXT_KEYS = {"title", "summary", "mine", "reporter_id", "reporter_name"}


async def items_of(client, kind=None, plan_id=None):
    items = (await client.get("/me/inbox")).json()["items"]
    return [
        i
        for i in items
        if (kind is None or i["kind"] == kind) and (plan_id is None or i["plan_id"] == plan_id)
    ]


async def card_of(client, plan_id):
    return (await client.get(f"/plans/{plan_id}/card")).json()


async def add_copy_plans(app, client, run_id, plan_id):
    """The 25 applied copies of `test_inbox_age_and_limit`: shared Change, no valid, no reporter."""
    household = app.state.wegotchu.household
    changes = await household.read(
        "MATCH (:Plan {id: $id})-[:HAS_CHANGE]->(c:Change) RETURN c.id AS id LIMIT 1",
        {"id": plan_id},
    )
    await household.write(
        "MATCH (r:Run {id: $run}), (p:Plan {id: $id})-[:APPROVED_BY]->(a:Approval {person_id: 'ellie'}), (c:Change {id: $change}) "
        "UNWIND range(1, 25) AS n CREATE (r)-[:PROPOSED]->(q:Plan {id: 'copy-' + toString(n), applied: true, applied_at: datetime()})-[:APPROVED_BY]->(a) CREATE (q)-[:HAS_CHANGE]->(c)",
        {"run": run_id, "id": plan_id, "change": changes[0]["id"]},
    )


@pytest.mark.parametrize(
    "days_before, shown",
    [
        (None, "16:45"),  # the example household's pinned clock: 15 December, whatever today is
        (0, "16:45"),
        (2, "Tue 16:45"),
        (9, "15 Dec 16:45"),
    ],
)
def test_card_and_inbox_word_the_closing_time_by_the_household_clock(tmp_path, days_before, shown):
    async def scenario():
        async with running(tmp_path) as (app, client):
            who = Who(app, client)
            _run, plan_id, _ = await new_plan(client)
            if days_before is not None:
                close = await close_of(app.state.wegotchu.household, plan_id)
                set_clock(app, close - timedelta(days=days_before, minutes=30))
            await who("ellie")
            [item] = await items_of(client, "approval_requested", plan_id)
            card = await card_of(client, plan_id)
            assert (card["closes_text"], item["closes_text"]) == (shown, shown)

    asyncio.run(scenario())


def test_inbox_request_carries_title_summary_mine_and_reporter(tmp_path):
    async def scenario():
        async with running(tmp_path) as (app, client):
            run_id, _ = await run_to_done(client)
            plan_id = (await client.get(f"/runs/{run_id}")).json()["plans"][0]["plan_id"]
            run_item = next(
                i for i in (await client.get("/thread")).json()["items"] if i["kind"] == "run"
            )
            for person in ("william", "ellie"):
                await use_member(app, client, person)
                [item] = await items_of(client, "approval_requested", plan_id)
                card = await card_of(client, plan_id)
                assert item["title"] == card["title"] and item["title"]
                assert item["summary"] == card["summary"] and item["summary"]
                assert item["mine"] == card["mine"]
                assert item["reporter_id"] == run_item["reporter_id"]
                assert item["reporter_name"] == run_item["reporter_name"]
                assert item["reporter_id"] is not None
                assert not [k for k in item if k.startswith("taker_") or k == "declined_at"]

    asyncio.run(scenario())


def test_inbox_title_and_mine_are_per_viewer(tmp_path):
    async def scenario():
        async with running(tmp_path) as (app, client):
            run_id, _ = await run_to_done(client)
            plan = (await client.get(f"/runs/{run_id}")).json()["plans"][0]
            seen = {}
            for person in plan["affected_people"]:
                await use_member(app, client, person)
                [item] = await items_of(client, "approval_requested", plan["plan_id"])
                card = await card_of(client, plan["plan_id"])
                # each member's own line, as the card writes it for that member
                assert item["mine"] == card["mine"] and item["title"] == card["title"]
                seen[person] = (item["title"], item["mine"])
            assert len(set(seen.values())) >= 2
            assert "Take " in seen["william"][1]
            assert len({title for title, _ in seen.values()}) >= 2

    asyncio.run(scenario())


def test_inbox_applied_item_has_taker_and_household_zone_time(tmp_path):
    async def scenario():
        async with running(tmp_path) as (app, client):
            run_id, _ = await run_to_done(client)
            plan = await approve_all(app, client, run_id)
            assert (await client.post(f"/plans/{plan['plan_id']}/apply")).status_code == 200
            state = app.state.wegotchu
            reassign = await state.household.read(
                "MATCH (:Plan {id: $id})-[:HAS_CHANGE]->(c:Change {kind: 'reassign'}) "
                "RETURN c.to_value AS to ORDER BY c.id",
                {"id": plan["plan_id"]},
            )
            taker = json.loads(reassign[0]["to"])["to_person_id"]
            name = (
                await state.household.read(
                    "MATCH (p:Person {id: $id}) RETURN p.name AS name", {"id": taker}
                )
            )[0]["name"]
            stored = (
                await state.household.read(
                    "MATCH (p:Plan {id: $id}) RETURN p.applied_at AS at", {"id": plan["plan_id"]}
                )
            )[0]["at"]

            async def check(expected_offset):
                for person in plan["affected_people"]:
                    await use_member(app, client, person)
                    [item] = await items_of(client, "plan_applied", plan["plan_id"])
                    assert OLD_KEYS["plan_applied"] <= set(item)
                    assert item["run_id"] == run_id
                    assert item["taker_id"] == taker and item["taker_name"] == name
                    assert item["title"] == (await card_of(client, plan["plan_id"]))["title"]
                    parsed = datetime.fromisoformat(item["applied_at"])
                    assert parsed == stored
                    assert parsed.utcoffset() == expected_offset(parsed)

            zone = state.onboarding.household_zone()
            assert stored.tzinfo is not None
            assert zone.utcoffset(stored) != timedelta(0)
            await check(lambda at: zone.utcoffset(at))
            state.onboarding._timezone = "Asia/Kolkata"
            await check(lambda _at: timedelta(hours=5, minutes=30))

    asyncio.run(scenario())


def test_inbox_applied_plan_with_a_dropped_commitment_keeps_its_title(tmp_path):
    async def scenario():
        async with running(tmp_path) as (app, client):
            household = app.state.wegotchu.household
            await seed_drop_plan(household)
            title = (
                await household.read(
                    "MATCH (c:Commitment {id: $id}) RETURN c.title AS title", {"id": GYM}
                )
            )[0]["title"]
            await use_member(app, client, "emma")
            body = {"person_id": "emma", "decision": "approve"}
            assert (await client.post("/plans/drop-plan/approve", json=body)).status_code == 200
            assert (await client.post("/plans/drop-plan/apply")).status_code == 200
            gone = await household.read("MATCH (c:Commitment {id: $id}) RETURN c.id", {"id": GYM})
            assert gone == []
            response = await client.get("/me/inbox")
            assert response.status_code == 200
            [item] = [i for i in response.json()["items"] if i["plan_id"] == "drop-plan"]
            assert item["kind"] == "plan_applied"
            assert title in item["summary"] and title in item["title"]
            assert item["taker_id"] is None and item["taker_name"] is None

    asyncio.run(scenario())


def test_inbox_declined_item_has_declined_at_and_reporter(tmp_path):
    async def scenario():
        async with running(tmp_path) as (app, client):
            who = Who(app, client)
            run_id, plan_id, _ = await new_plan(client)
            await who("william")
            assert (await decline(client, plan_id, "william")).status_code == 200
            await settle(app)
            # a second decline: the item names the alphabetically first decliner (ellie), and
            # its time must be that person's own decline, not the earlier one from william
            await who("ellie")
            assert (await decline(client, plan_id, "ellie")).status_code == 200
            await settle(app)
            await who("sarah")
            [item] = await items_of(client, "plan_declined", plan_id)
            stored = (
                await app.state.wegotchu.household.read(
                    "MATCH (:Plan {id: $id})-[:APPROVED_BY]->(a:Approval {person_id: 'ellie', "
                    "decision: 'decline'}) RETURN a.ts AS ts",
                    {"id": plan_id},
                )
            )[0]["ts"]
            earlier = (
                await app.state.wegotchu.household.read(
                    "MATCH (:Plan {id: $id})-[:APPROVED_BY]->(a:Approval {person_id: 'william', "
                    "decision: 'decline'}) RETURN a.ts AS ts",
                    {"id": plan_id},
                )
            )[0]["ts"]
            assert stored.tzinfo is not None and earlier.tzinfo is not None
            assert earlier < stored
            declined_at = datetime.fromisoformat(item["declined_at"])
            zone = app.state.wegotchu.onboarding.household_zone()
            assert declined_at == stored
            assert declined_at.utcoffset() == zone.utcoffset(declined_at)
            assert zone.utcoffset(stored) != timedelta(0)
            assert {k: item[k] for k in OLD_KEYS["plan_declined"]} == {
                "kind": "plan_declined",
                "run_id": run_id,
                "plan_id": plan_id,
                "person_id": "ellie",
            }
            assert item["reporter_id"] == "sarah" and item["reporter_name"]
            assert item["title"] and item["summary"]
            assert not [k for k in item if k.startswith("taker_")]

    asyncio.run(scenario())


def test_inbox_new_fields_are_null_not_errors_when_data_is_missing(tmp_path):
    async def scenario():
        async with running(tmp_path) as (app, client):
            run_id, _ = await run_to_done(client)
            plan = await approve_all(app, client, run_id)
            assert (await client.post(f"/plans/{plan['plan_id']}/apply")).status_code == 200
            await use_member(app, client, "ellie")
            await add_copy_plans(app, client, run_id, plan["plan_id"])
            response = await client.get("/me/inbox")
            assert response.status_code == 200
            items = response.json()["items"]
            assert len(items) == 20
            for item in items:
                assert TEXT_KEYS | {"taker_id", "taker_name"} <= set(item)
                assert isinstance(item["title"], str) and isinstance(item["summary"], str)

    asyncio.run(scenario())


def test_inbox_makes_one_household_read(tmp_path):
    async def scenario():
        async with running(tmp_path) as (app, client):
            run_id, _ = await run_to_done(client)
            plan = await approve_all(app, client, run_id)
            assert (await client.post(f"/plans/{plan['plan_id']}/apply")).status_code == 200
            await use_member(app, client, "ellie")
            await add_copy_plans(app, client, run_id, plan["plan_id"])
            household = app.state.wegotchu.household
            original = household.read
            calls = []

            async def counted(cypher, *args, **kwargs):
                calls.append(cypher)
                return await original(cypher, *args, **kwargs)

            household.read = counted
            try:
                response = await client.get("/me/inbox")
            finally:
                household.read = original
            assert response.status_code == 200 and len(response.json()["items"]) == 20
            # the inbox's own read is one; the only other read is the auth middleware's member lookup
            assert len([c for c in calls if ":Plan" in c]) == 1, calls
            assert all(
                c.startswith("MATCH (p:Person {id: $person_id})") for c in calls if ":Plan" not in c
            ), calls
            assert len(calls) <= 2, calls

    asyncio.run(scenario())


def test_inbox_never_carries_private_text_or_other_members_lines(tmp_path):
    async def scenario():
        async with running(tmp_path) as (app, client):
            seed = load_seed(Path(__file__).resolve().parents[2] / "seed")
            secrets = []
            for private in seed.private.values():
                secrets += [c.private_text for c in private.constraints]
                secrets += [i.text for i in [*private.preferences, *private.limits]]
            secrets = [s for s in secrets if s]
            assert secrets
            async with app.state.wegotchu.notifier.subscribe("ellie") as events:
                run_id, _ = await run_to_done(client)
                observed = []
                while True:
                    event = await asyncio.wait_for(anext(events), 3)
                    observed.append(event)
                    if event["kind"] == "run_updated":
                        break
            assert not [e for e in observed if {"title", "summary", "mine"} & set(e)]
            plan = (await client.get(f"/runs/{run_id}")).json()["plans"][0]
            mines, silent = [], []
            for person in ("sarah", "william", "ellie", "emma"):
                await use_member(app, client, person)
                body = (await client.get("/me/inbox")).json()
                assert not any(secret in json.dumps(body) for secret in secrets)
                heard = [i for i in body["items"] if i["plan_id"] == plan["plan_id"]]
                mines += [i["mine"] for i in heard if i["mine"]]
                if not heard:
                    silent.append((person, body))
            assert silent and mines
            for person, body in silent:
                assert person not in plan["affected_people"]
                assert not any(mine in json.dumps(body) for mine in mines)

    asyncio.run(scenario())


def test_inbox_existing_fields_are_unchanged(tmp_path):
    async def scenario():
        async with running(tmp_path) as (app, client):
            household = app.state.wegotchu.household
            who = Who(app, client)
            run_id, plan_id, _ = await new_plan(client)
            started = (
                await household.read(
                    "MATCH (r:Run {id: $id}) RETURN r.started_at AS at", {"id": run_id}
                )
            )[0]["at"]
            await who("ellie")
            [item] = await items_of(client, "approval_requested", plan_id)
            assert {k: item[k] for k in OLD_KEYS["approval_requested"]} == {
                "kind": "approval_requested",
                "run_id": run_id,
                "plan_id": plan_id,
                "created_at": started.isoformat(),
                "closes_at": (await card_of(client, plan_id))["closes_at"],
            }
            await who("william")
            assert (await decline(client, plan_id, "william")).status_code == 200
            await settle(app)
            await who("ellie")
            [declined] = await items_of(client, "plan_declined", plan_id)
            assert declined["person_id"] == "william" and declined["run_id"] == run_id

    asyncio.run(scenario())


def test_inbox_text_takes_the_first_reassign_by_change_id_and_survives_no_changes():
    from zoneinfo import ZoneInfo

    from backend.app.thread import inbox_text

    zone = ZoneInfo("America/Los_Angeles")
    start = datetime.fromisoformat("2026-12-15T17:30:00-08:00")

    def change(change_id, title, to):
        return {
            "id": change_id,
            "original": json.dumps({"owner_id": "sarah"}),
            "change": json.dumps({"kind": "reassign", "to_person_id": to}),
            "owner": "sarah",
            "required": "sarah",
            "kind": "reassign",
            "title": title,
            "start": start,
            "owner_id": "sarah",
        }

    people = [
        {"id": "sarah", "name": "Sarah", "dependent": False},
        {"id": "ellie", "name": "Ellie", "dependent": False},
        {"id": "william", "name": "William", "dependent": False},
    ]
    row = {
        "people": people,
        "applied": True,
        # listed out of order on purpose: the card orders changes by id
        "changes": [change("b", "Pickup", "william"), change("a", "Lunch", "ellie")],
        "reporters": [None, "sarah"],
    }
    text = inbox_text(row, "sarah", zone)
    assert (text["taker_id"], text["taker_name"]) == ("ellie", "Ellie")
    assert text["title"] == "Lunch is covered"
    assert text["summary"] == "Ellie takes Lunch and William takes Pickup"
    assert (text["reporter_id"], text["reporter_name"]) == ("sarah", "Sarah")
    empty = inbox_text({**row, "changes": [], "reporters": []}, "sarah", zone)
    assert empty == {
        "title": "Here's the fix",
        "summary": "",
        "mine": None,
        "reporter_id": None,
        "reporter_name": None,
        "taker_id": None,
        "taker_name": None,
    }


def _text_row(changes, *, applied=False):
    people = [
        {"id": "sarah", "name": "Sarah", "dependent": False},
        {"id": "william", "name": "William", "dependent": False},
    ]
    return {"people": people, "applied": applied, "changes": changes, "reporters": ["sarah"]}


def _bad_change(change_id, kind, to_value, *, start="2026-12-15T17:30:00-08:00", original="{}"):
    return {
        "id": change_id,
        "original": original,
        "change": to_value,
        "owner": "sarah",
        "required": "sarah",
        "kind": kind,
        "title": "Pickup",
        "start": datetime.fromisoformat(start) if start else None,
        "owner_id": "sarah",
    }


def test_inbox_text_leaves_out_changes_missing_the_key_their_kind_needs():
    from zoneinfo import ZoneInfo

    from backend.app.thread import inbox_text

    zone = ZoneInfo("America/Los_Angeles")
    good = _bad_change("b", "reassign", json.dumps({"to_person_id": "william"}))
    for bad in (
        _bad_change("a", "reassign", "{}"),
        _bad_change("a", "reassign", None),
        _bad_change("a", "reassign", json.dumps({"to_person_id": None})),
        _bad_change("a", "move", json.dumps({"new_start": None})),
        _bad_change("a", "move", "{}"),
    ):
        text = inbox_text(_text_row([bad, good]), "sarah", zone)
        assert text["summary"] == "William takes Pickup", bad["kind"]
        assert (text["taker_id"], text["taker_name"]) == ("william", "William")
        assert text["title"] == "Here's the fix"
        assert text["mine"] == "Hand Pickup to William"


def test_inbox_text_returns_the_null_shape_when_a_row_cannot_be_read():
    from zoneinfo import ZoneInfo

    from backend.app.thread import inbox_text

    zone = ZoneInfo("America/Los_Angeles")
    unreadable = (
        # the viewer's own reassign has no start to show and no new_start
        _bad_change("a", "reassign", json.dumps({"to_person_id": "sarah"}), start=None),
        _bad_change("a", "reassign", json.dumps({"to_person_id": "william"}), original="{not json"),
    )
    for change in unreadable:
        assert inbox_text(_text_row([change]), "sarah", zone) == {
            "title": "Here's the fix",
            "summary": "",
            "mine": None,
            "reporter_id": "sarah",
            "reporter_name": "Sarah",
            "taker_id": None,
            "taker_name": None,
        }


def test_inbox_answers_when_one_plan_has_a_malformed_change(tmp_path):
    async def scenario():
        async with running(tmp_path) as (app, client):
            run_id, _ = await run_to_done(client)
            plan = await approve_all(app, client, run_id)
            assert (await client.post(f"/plans/{plan['plan_id']}/apply")).status_code == 200
            household = app.state.wegotchu.household
            await use_member(app, client, "ellie")
            before = await items_of(client, "plan_applied", plan["plan_id"])
            assert len(before) == 1
            source = await household.read(
                "MATCH (:Plan {id: $id})-[:HAS_CHANGE]->(c:Change) RETURN c.commitment_id AS id LIMIT 1",
                {"id": plan["plan_id"]},
            )
            await household.write(
                "MATCH (r:Run {id: $run}), (p:Plan {id: $id})-[:APPROVED_BY]->(a:Approval {person_id: 'ellie'}) "
                "CREATE (r)-[:PROPOSED]->(q:Plan {id: 'bad-plan', applied: true, applied_at: datetime()})"
                "-[:APPROVED_BY]->(a) "
                "CREATE (q)-[:HAS_CHANGE]->(:Change {id: 'bad-change', kind: 'reassign', "
                "commitment_id: $commitment, from_value: '{}', to_value: '{}'})",
                {"run": run_id, "id": plan["plan_id"], "commitment": source[0]["id"]},
            )
            response = await client.get("/me/inbox")
            assert response.status_code == 200, response.text
            items = response.json()["items"]
            assert [i for i in items if i["plan_id"] == plan["plan_id"]] == before
            bad = [i for i in items if i["plan_id"] == "bad-plan"]
            assert len(bad) == 1
            assert all(isinstance(i["title"], str) for i in bad)

    asyncio.run(scenario())


def test_inbox_stops_at_twenty_when_the_twentieth_item_is_a_decline(tmp_path):
    async def scenario():
        async with running(tmp_path) as (app, client):
            run_id, _ = await run_to_done(client)
            plan = await approve_all(app, client, run_id)
            assert (await client.post(f"/plans/{plan['plan_id']}/apply")).status_code == 200
            household = app.state.wegotchu.household
            await use_member(app, client, "ellie")
            # a newer run with 25 plans, ordered by id: cap-101 .. cap-125
            await household.write(
                "MATCH (p:Plan {id: $id})-[:APPROVED_BY]->(a:Approval {person_id: 'ellie'}), "
                "(p)-[:HAS_CHANGE]->(c:Change) "
                "MATCH (:Commitment {id: c.commitment_id, owner_id: 'ellie'}) WITH a, c LIMIT 1 "
                "CREATE (r:Run {id: 'cap-run', mode: 'graph', started_at: datetime($started)}) "
                "WITH r, a, c UNWIND range(101, 125) AS n "
                "CREATE (r)-[:PROPOSED]->(q:Plan {id: 'cap-' + toString(n), valid: true, "
                "applied: true, applied_at: datetime()})-[:APPROVED_BY]->(a) "
                "CREATE (q)-[:HAS_CHANGE]->(c)",
                {"id": plan["plan_id"], "started": "2030-01-01T00:00:00+00:00"},
            )
            # the 20th row of the list (cap-120) is an open plan that william declined
            await household.write(
                "MATCH (q:Plan {id: 'cap-120'}) SET q.applied = false, q.applied_at = null "
                "WITH q MATCH (q)-[r:APPROVED_BY]->(:Approval) DELETE r "
                "CREATE (q)-[:APPROVED_BY]->(:Approval {person_id: 'william', "
                "decision: 'decline', ts: datetime()})"
            )
            # the copied change was made for the calendar as it is now, so the plan still fits
            await household.write(
                "MATCH (:Plan {id: 'cap-120'})-[:HAS_CHANGE]->(c:Change) "
                "MATCH (live:Commitment {id: c.commitment_id}) SET c.version = live.version"
            )
            response = await client.get("/me/inbox")
            assert response.status_code == 200
            items = response.json()["items"]
            assert items[19]["plan_id"] == "cap-120" and items[19]["kind"] == "plan_declined"
            assert len(items) == 20

    asyncio.run(scenario())
