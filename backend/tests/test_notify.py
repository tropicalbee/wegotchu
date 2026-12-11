import asyncio
import json

from backend.tests.test_api import running, use_member
from backend.tests.test_e2e import approve_all, run_to_done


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
